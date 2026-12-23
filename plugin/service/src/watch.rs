//! Folder watches that report changed file names to the server loop, waking it
//! through a `mio::Waker`. No thread here wakes unless the system has news.
//! `Folders` keeps the folders that pages hold watched.

use std::collections::HashMap;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use mio::Waker;

/// How long after a watched folder is lost it is watched again, as
/// `REWATCH_SECONDS` of `reviewserve.py`.
const REWATCH: Duration = Duration::from_secs(1);

struct Folder {
    holders: usize,
    /// The index of its watch.
    index: usize,
    /// When to try again, while it is not watched.
    retry_at: Option<Instant>,
}

/// The folders that are held, each watched once however many hold it. A folder
/// that is removed, or that cannot be watched, is tried every second until the
/// watch is in place or nothing holds it. The watch thread starts with the
/// first folder held, and one that ended on an error is replaced when a watch
/// is next needed.
pub struct Folders {
    waker: Arc<Waker>,
    watcher: Option<Watcher>,
    held: HashMap<PathBuf, Folder>,
    last_index: usize,
}

impl Folders {
    pub fn new(waker: Arc<Waker>) -> Self {
        Self { waker, watcher: None, held: HashMap::new(), last_index: 0 }
    }

    pub fn hold(&mut self, path: &Path) {
        if let Some(folder) = self.held.get_mut(path) {
            folder.holders += 1;
            return;
        }
        let (index, watched) = self.watch(path);
        // A folder that is not there yet is expected, and tried again.
        if let Err(error) = &watched
            && error.kind() != io::ErrorKind::NotFound
        {
            eprintln!("compass-review-service: watch {}: {error}", path.display());
        }
        let retry_at = watched.is_err().then(|| Instant::now() + REWATCH);
        self.held.insert(path.to_path_buf(), Folder { holders: 1, index, retry_at });
    }

    /// Gives up one hold of `path`; the last one ends its watch and closes the
    /// folder.
    pub fn release(&mut self, path: &Path) {
        let Some(folder) = self.held.get_mut(path) else {
            return;
        };
        folder.holders -= 1;
        if folder.holders > 0 {
            return;
        }
        let index = folder.index;
        self.held.remove(path);
        if let Some(watcher) = &mut self.watcher {
            watcher.remove(index);
        }
    }

    /// Watches `path` under a new index, and tells whether the watch is in
    /// place.
    fn watch(&mut self, path: &Path) -> (usize, io::Result<()>) {
        self.last_index += 1;
        let index = self.last_index;
        let watcher = match self.watcher.take() {
            Some(watcher) if !watcher.is_gone() => Ok(watcher),
            gone => {
                // Its watches ended with it, whether or not it told of them.
                if gone.is_some() {
                    let now = Instant::now();
                    for folder in self.held.values_mut() {
                        folder.retry_at.get_or_insert(now);
                    }
                }
                drop(gone);
                Watcher::new(Arc::clone(&self.waker))
            }
        };
        (index, watcher.and_then(|watcher| self.watcher.insert(watcher).add(index, path)))
    }

    /// Takes what the watches report: a lost folder is let go and tried again.
    pub fn take_changes(&mut self) {
        let Some(watcher) = &mut self.watcher else {
            return;
        };
        while let Some((index, change)) = watcher.next_change() {
            if matches!(change, Change::File(_)) {
                continue;
            }
            if let Some(folder) = self.held.values_mut().find(|folder| folder.index == index) {
                watcher.remove(index);
                folder.retry_at = Some(Instant::now() + REWATCH);
            }
        }
    }

    /// Tries the folders whose time to be watched again has come.
    pub fn retry(&mut self, now: Instant) {
        let due: Vec<PathBuf> = self
            .held
            .iter()
            .filter(|(_, folder)| folder.retry_at.is_some_and(|at| at <= now))
            .map(|(path, _)| path.clone())
            .collect();
        for path in due {
            let (index, watched) = self.watch(&path);
            if let Some(folder) = self.held.get_mut(&path) {
                folder.index = index;
                folder.retry_at = watched.is_err().then(|| now + REWATCH);
            }
        }
    }

    pub fn next_retry(&self) -> Option<Instant> {
        self.held.values().filter_map(|folder| folder.retry_at).min()
    }
}

/// What a watch reports about its folder.
pub enum Change {
    /// A file changed; an empty name says the system dropped records and any
    /// file may have changed.
    File(#[cfg_attr(not(test), allow(dead_code))] String),
    /// The watch is over: the folder was removed or cannot be read.
    Lost,
}

#[cfg(windows)]
pub use windows::Watcher;

#[cfg(not(windows))]
pub use portable::Watcher;

/// `ReadDirectoryChangesW` on one completion port, served by one thread that
/// owns every watched handle and its buffer.
#[cfg(windows)]
mod windows {
    use std::collections::{HashMap, HashSet};
    use std::io;
    use std::os::windows::ffi::OsStrExt;
    use std::path::{Path, PathBuf};
    use std::ptr::{null, null_mut};
    use std::sync::Arc;
    use std::sync::mpsc::{Receiver, Sender, channel};
    use std::thread::{self, JoinHandle};

    use mio::Waker;

    use super::Change;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OVERLAPPED, FILE_LIST_DIRECTORY,
        FILE_NOTIFY_CHANGE_DIR_NAME, FILE_NOTIFY_CHANGE_FILE_NAME, FILE_NOTIFY_CHANGE_LAST_WRITE,
        FILE_NOTIFY_CHANGE_SIZE, FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
        ReadDirectoryChangesW,
    };
    use windows_sys::Win32::System::IO::{
        CreateIoCompletionPort, GetQueuedCompletionStatus, OVERLAPPED, PostQueuedCompletionStatus,
    };

    const COMMAND: usize = 0;
    const BUFFER_WORDS: usize = 16 * 1024;

    enum Command {
        Add { index: usize, folder: PathBuf, reply: Sender<io::Result<()>> },
        Remove { index: usize },
        Stop,
    }

    struct Watch {
        index: usize,
        handle: HANDLE,
        closing: bool,
        overlapped: OVERLAPPED,
        /// On the heap: it is larger than the watch thread's stack can spare.
        buffer: Box<[u32]>,
    }

    pub struct Watcher {
        port: usize,
        commands: Sender<Command>,
        changes: Receiver<(usize, Change)>,
        thread: Option<JoinHandle<()>>,
    }

    impl Drop for Watcher {
        /// Ends the watch thread, which closes every watched folder, then
        /// closes the completion port.
        fn drop(&mut self) {
            // A thread that was not told to stop is not waited for.
            if self.send(Command::Stop).is_ok()
                && let Some(thread) = self.thread.take()
            {
                let _ = thread.join();
            }
            unsafe { CloseHandle(self.port as HANDLE) };
        }
    }

    impl Watcher {
        pub fn new(waker: Arc<Waker>) -> io::Result<Self> {
            let port = unsafe { CreateIoCompletionPort(INVALID_HANDLE_VALUE, null_mut(), 0, 1) };
            if port.is_null() {
                return Err(io::Error::last_os_error());
            }
            let port = port as usize;
            let (commands, command_queue) = channel();
            let (change_queue, changes) = channel();
            let thread = thread::Builder::new()
                .name("watch".into())
                .stack_size(128 * 1024)
                .spawn(move || serve(port as HANDLE, command_queue, change_queue, waker))?;
            Ok(Self { port, commands, changes, thread: Some(thread) })
        }

        fn send(&self, command: Command) -> io::Result<()> {
            self.commands.send(command).map_err(|_| io::Error::other("the watch thread is gone"))?;
            let posted = unsafe { PostQueuedCompletionStatus(self.port as HANDLE, 0, COMMAND, null()) };
            if posted == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
        }

        /// Watches `folder`; the watch is in place when this returns.
        pub fn add(&mut self, index: usize, folder: &Path) -> io::Result<()> {
            let (reply, answer) = channel();
            self.send(Command::Add { index, folder: folder.to_path_buf(), reply })?;
            answer.recv().map_err(|_| io::Error::other("the watch thread is gone"))?
        }

        /// Stops the watch of `index` and closes its folder handle.
        pub fn remove(&mut self, index: usize) {
            let _ = self.send(Command::Remove { index });
        }

        pub fn next_change(&mut self) -> Option<(usize, Change)> {
            self.changes.try_recv().ok()
        }

        /// Whether the watch thread has ended, so nothing is watched any more.
        pub fn is_gone(&self) -> bool {
            self.thread.as_ref().is_none_or(JoinHandle::is_finished)
        }

        /// Closes the completion port under the watch thread, whose wait on it
        /// then fails.
        #[cfg(test)]
        pub fn break_port(&mut self) {
            unsafe { CloseHandle(self.port as HANDLE) };
            self.port = 0;
        }
    }

    fn read_changes(watch: &mut Watch) -> io::Result<()> {
        watch.overlapped = OVERLAPPED::default();
        let filter = FILE_NOTIFY_CHANGE_FILE_NAME
            | FILE_NOTIFY_CHANGE_DIR_NAME
            | FILE_NOTIFY_CHANGE_SIZE
            | FILE_NOTIFY_CHANGE_LAST_WRITE;
        let started = unsafe {
            ReadDirectoryChangesW(
                watch.handle,
                watch.buffer.as_mut_ptr().cast(),
                size_of_val(&*watch.buffer) as u32,
                0,
                filter,
                null_mut(),
                &mut watch.overlapped,
                None,
            )
        };
        if started == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
    }

    fn open(port: HANDLE, key: usize, index: usize, folder: &Path) -> io::Result<Box<Watch>> {
        let wide: Vec<u16> = folder.as_os_str().encode_wide().chain([0]).collect();
        let handle = unsafe {
            CreateFileW(
                wide.as_ptr(),
                FILE_LIST_DIRECTORY,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                null(),
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED,
                null_mut(),
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        let mut watch = Box::new(Watch {
            index,
            handle,
            closing: false,
            overlapped: OVERLAPPED::default(),
            buffer: vec![0; BUFFER_WORDS].into_boxed_slice(),
        });
        let associated = unsafe { CreateIoCompletionPort(handle, port, key, 0) };
        let result = if associated.is_null() { Err(io::Error::last_os_error()) } else { read_changes(&mut watch) };
        match result {
            Ok(()) => Ok(watch),
            Err(error) => {
                unsafe { CloseHandle(handle) };
                Err(error)
            }
        }
    }

    /// The distinct names in one buffer of `FILE_NOTIFY_INFORMATION` records.
    fn changed_names(buffer: &[u32], length: usize) -> Vec<String> {
        let bytes: Vec<u8> = buffer.iter().flat_map(|word| word.to_le_bytes()).take(length).collect();
        let word = |at: usize| bytes.get(at..at + 4).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]) as usize);
        let mut names = Vec::new();
        let mut seen = HashSet::new();
        let mut at = 0;
        while let (Some(next), Some(size)) = (word(at), word(at + 8)) {
            let Some(raw) = bytes.get(at + 12..at + 12 + size) else {
                break;
            };
            let units: Vec<u16> = raw.chunks_exact(2).map(|p| u16::from_le_bytes([p[0], p[1]])).collect();
            let name = String::from_utf16_lossy(&units);
            if seen.insert(name.clone()) {
                names.push(name);
            }
            if next == 0 {
                break;
            }
            at += next;
        }
        names
    }

    fn serve(port: HANDLE, commands: Receiver<Command>, changes: Sender<(usize, Change)>, waker: Arc<Waker>) {
        let mut watches: HashMap<usize, Box<Watch>> = HashMap::new();
        let mut next_key = COMMAND + 1;
        let mut stopping = false;
        // A watch stays until its pending read has completed, so a stop waits
        // for each one before its buffer is freed.
        while !(stopping && watches.is_empty()) {
            let (mut length, mut key, mut overlapped) = (0u32, 0usize, null_mut());
            let ok = unsafe { GetQueuedCompletionStatus(port, &mut length, &mut key, &mut overlapped, u32::MAX) };
            if ok == 0 && overlapped.is_null() {
                eprintln!("compass-review-service: watch: {}", io::Error::last_os_error());
                for watch in watches.values().filter(|w| !w.closing) {
                    let _ = changes.send((watch.index, Change::Lost));
                }
                for watch in watches.values().filter(|w| !w.closing) {
                    unsafe { CloseHandle(watch.handle) };
                }
                // A pending read may still write into its buffer.
                std::mem::forget(watches);
                let _ = waker.wake();
                return;
            }
            if key == COMMAND {
                while let Ok(command) = commands.try_recv() {
                    match command {
                        Command::Add { index, folder, reply } => {
                            let result = open(port, next_key, index, &folder).map(|watch| {
                                watches.insert(next_key, watch);
                                next_key += 1;
                            });
                            let _ = reply.send(result);
                        }
                        Command::Remove { index } => {
                            for watch in watches.values_mut().filter(|w| w.index == index && !w.closing) {
                                // Closing the handle completes its pending read,
                                // which frees the buffer below.
                                watch.closing = true;
                                unsafe { CloseHandle(watch.handle) };
                            }
                        }
                        Command::Stop => {
                            stopping = true;
                            for watch in watches.values_mut().filter(|w| !w.closing) {
                                watch.closing = true;
                                unsafe { CloseHandle(watch.handle) };
                            }
                        }
                    }
                }
                continue;
            }
            let Some(watch) = watches.get_mut(&key) else {
                continue;
            };
            if watch.closing {
                watches.remove(&key);
                continue;
            }
            let index = watch.index;
            if ok != 0 {
                let mut names = changed_names(&watch.buffer, length as usize);
                if names.is_empty() {
                    // The system dropped records: the folder changed, by unnamed files.
                    names.push(String::new());
                }
                for name in names {
                    let _ = changes.send((index, Change::File(name)));
                }
            }
            if ok == 0 || read_changes(watch).is_err() {
                unsafe { CloseHandle(watch.handle) };
                watches.remove(&key);
                let _ = changes.send((index, Change::Lost));
            }
            let _ = waker.wake();
        }
    }
}

/// The system's native watcher through the `notify` crate.
#[cfg(not(windows))]
mod portable {
    use std::collections::HashMap;
    use std::io;
    use std::path::{Path, PathBuf};
    use std::sync::mpsc::{Receiver, channel};
    use std::sync::{Arc, Mutex};

    use mio::Waker;

    use super::Change;
    use notify::{EventKind, RecommendedWatcher, RecursiveMode, Watcher as _};

    pub struct Watcher {
        inner: RecommendedWatcher,
        folders: Arc<Mutex<HashMap<PathBuf, usize>>>,
        changes: Receiver<(usize, Change)>,
    }

    impl Watcher {
        pub fn new(waker: Arc<Waker>) -> io::Result<Self> {
            let folders: Arc<Mutex<HashMap<PathBuf, usize>>> = Arc::default();
            let (queue, changes) = channel();
            let known = Arc::clone(&folders);
            let inner = notify::recommended_watcher(move |result: notify::Result<notify::Event>| {
                let Ok(event) = result else { return };
                if matches!(event.kind, EventKind::Access(_)) {
                    return;
                }
                let Ok(known) = known.lock() else { return };
                if event.need_rescan() {
                    // The system dropped records: any watched folder may have changed.
                    for &index in known.values() {
                        let _ = queue.send((index, Change::File(String::new())));
                    }
                }
                for path in &event.paths {
                    if let (true, Some(&index)) = (event.kind.is_remove(), known.get(path)) {
                        let _ = queue.send((index, Change::Lost));
                        continue;
                    }
                    let index = path.parent().and_then(|folder| known.get(folder));
                    if let (Some(&index), Some(name)) = (index, path.file_name()) {
                        let _ = queue.send((index, Change::File(name.to_string_lossy().into_owned())));
                    }
                }
                let _ = waker.wake();
            })
            .map_err(io::Error::other)?;
            Ok(Self { inner, folders, changes })
        }

        /// Watches `folder`; the watch is in place when this returns.
        pub fn add(&mut self, index: usize, folder: &Path) -> io::Result<()> {
            let gone = || io::Error::other("the watch thread is gone");
            // The folder is known before the watch starts, so no event is dropped.
            self.folders.lock().map_err(|_| gone())?.insert(folder.to_path_buf(), index);
            let watched = self.inner.watch(folder, RecursiveMode::NonRecursive);
            if watched.is_err() {
                self.folders.lock().map_err(|_| gone())?.remove(folder);
            }
            watched.map_err(io::Error::other)
        }

        pub fn remove(&mut self, index: usize) {
            let Ok(mut known) = self.folders.lock() else { return };
            let folder = known.iter().find(|(_, held)| **held == index).map(|(folder, _)| folder.clone());
            if let Some(folder) = folder {
                known.remove(&folder);
                drop(known);
                let _ = self.inner.unwatch(&folder);
            }
        }

        pub fn next_change(&mut self) -> Option<(usize, Change)> {
            self.changes.try_recv().ok()
        }

        /// The system's watcher gives no sign that its thread has ended.
        pub fn is_gone(&self) -> bool {
            false
        }
    }
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::sync::Arc;
    use std::time::{Duration, Instant};

    use mio::{Events, Poll, Token, Waker};

    #[cfg(windows)]
    use super::Folders;
    use super::{Change, Watcher};

    struct Rig {
        poll: Poll,
        watcher: Watcher,
        root: PathBuf,
    }

    impl Rig {
        fn new(name: &str) -> Self {
            let poll = Poll::new().unwrap();
            let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
            let root = std::env::temp_dir().join(format!("crs-watch-{name}-{}", std::process::id()));
            fs::create_dir_all(&root).unwrap();
            Self { poll, watcher: Watcher::new(waker).unwrap(), root }
        }

        fn folder(&self, name: &str) -> PathBuf {
            let folder = self.root.join(name);
            fs::create_dir_all(&folder).unwrap();
            folder
        }

        /// The changes that arrive within `time`, the loop woken for each;
        /// a lost watch reads as `None`.
        fn collect(&mut self, time: Duration) -> Vec<(usize, Option<String>)> {
            let end = Instant::now() + time;
            let mut events = Events::with_capacity(8);
            let mut found = Vec::new();
            while let Some(left) = end.checked_duration_since(Instant::now()) {
                self.poll.poll(&mut events, Some(left)).unwrap();
                while let Some((index, change)) = self.watcher.next_change() {
                    found.push((
                        index,
                        match change {
                            Change::File(name) => Some(name),
                            Change::Lost => None,
                        },
                    ));
                }
            }
            found
        }

        fn end(self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    const SHORT: Duration = Duration::from_millis(700);

    fn write(folder: &Path, name: &str) {
        fs::write(folder.join(name), "x").unwrap();
    }

    fn named(found: &[(usize, Option<String>)], index: usize, name: &str) -> bool {
        found.iter().any(|(held, change)| *held == index && change.as_deref() == Some(name))
    }

    #[test]
    fn dropping_the_watcher_ends_its_thread() {
        let poll = Poll::new().unwrap();
        let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
        let root = std::env::temp_dir().join(format!("crs-watch-drop-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let mut watcher = Watcher::new(Arc::clone(&waker)).unwrap();
        watcher.add(1, &root).unwrap();
        write(&root, "last.json");
        drop(watcher);
        // The watch thread holds a share of the waker until it returns.
        let end = Instant::now() + Duration::from_secs(5);
        while Arc::strong_count(&waker) > 1 && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(Arc::strong_count(&waker), 1, "the watch thread still runs");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_folder_that_cannot_be_watched_is_an_error_and_the_next_watch_works() {
        let mut rig = Rig::new("refused");
        let good = rig.folder("good");
        assert!(rig.watcher.add(1, &rig.root.join("missing")).is_err(), "a missing folder");
        if cfg!(windows) {
            write(&rig.root, "plain.txt");
            assert!(rig.watcher.add(1, &rig.root.join("plain.txt")).is_err(), "a file");
        }
        rig.watcher.add(2, &good).unwrap();
        write(&good, "after.json");
        let found = rig.collect(SHORT);
        assert!(named(&found, 2, "after.json"), "{found:?}");
        assert!(found.iter().all(|(index, change)| *index == 2 && change.is_some()), "{found:?}");
        rig.end();
    }

    #[test]
    fn each_change_is_reported_by_file_name_under_its_folder() {
        let mut rig = Rig::new("names");
        let (first, second) = (rig.folder("first"), rig.folder("jardim de verão"));
        rig.watcher.add(1, &first).unwrap();
        rig.watcher.add(2, &second).unwrap();
        write(&first, "a.json");
        write(&second, "verão.json");
        let found = rig.collect(SHORT);
        assert!(named(&found, 1, "a.json") && named(&found, 2, "verão.json"), "{found:?}");
        assert!(!named(&found, 2, "a.json") && !named(&found, 1, "verão.json"), "{found:?}");
        rig.end();
    }

    #[cfg(windows)]
    #[test]
    fn a_watch_thread_that_fails_is_replaced_and_leaves_no_folder_open() {
        let rig = Rig::new("dead");
        let (outer, moved) = (rig.folder("outer"), rig.root.join("moved"));
        let (first, second) = (rig.folder("outer/first"), rig.folder("second"));
        let poll = Poll::new().unwrap();
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap()));
        folders.hold(&first);
        // The thread is left to reach its wait.
        std::thread::sleep(Duration::from_millis(100));
        folders.watcher.as_mut().unwrap().break_port();
        let end = Instant::now() + Duration::from_secs(5);
        while !folders.watcher.as_ref().unwrap().is_gone() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(folders.watcher.as_ref().unwrap().is_gone(), "the watch thread still runs");

        // The next need replaces the watcher, before any loss was taken from it.
        folders.hold(&second);
        folders.retry(Instant::now());
        assert!(!folders.watcher.as_ref().unwrap().is_gone(), "the dead watcher is kept");
        assert_eq!(folders.next_retry(), None, "a folder is left unwatched");
        write(&first, "again.json");
        std::thread::sleep(SHORT);
        let watcher = folders.watcher.as_mut().unwrap();
        let changed: Vec<String> = std::iter::from_fn(|| watcher.next_change())
            .filter_map(|(_, change)| match change {
                Change::File(name) => Some(name),
                Change::Lost => None,
            })
            .collect();
        assert!(changed.contains(&"again.json".to_string()), "{changed:?}");

        folders.release(&first);
        folders.release(&second);
        // A folder that holds an open handle cannot be renamed.
        let end = Instant::now() + Duration::from_secs(5);
        while fs::rename(&outer, &moved).is_err() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(moved.exists(), "a handle of the failed thread is still open");
        rig.end();
    }

    #[test]
    fn a_removed_folder_is_reported_lost_once() {
        let mut rig = Rig::new("lost");
        let folder = rig.folder("goes");
        rig.watcher.add(3, &folder).unwrap();
        fs::remove_dir(&folder).unwrap();
        let found = rig.collect(Duration::from_secs(2));
        assert_eq!(found.iter().filter(|(index, change)| *index == 3 && change.is_none()).count(), 1, "{found:?}");
        rig.end();
    }

    #[test]
    fn a_removed_watch_reports_nothing_and_its_index_can_be_watched_again() {
        let mut rig = Rig::new("again");
        let (old, new) = (rig.folder("old"), rig.folder("new"));
        rig.watcher.add(4, &old).unwrap();
        rig.watcher.remove(4);
        rig.watcher.add(4, &new).unwrap();
        write(&old, "stale.json");
        write(&new, "fresh.json");
        let found = rig.collect(SHORT);
        assert!(named(&found, 4, "fresh.json"), "{found:?}");
        assert!(!named(&found, 4, "stale.json"), "{found:?}");
        assert!(found.iter().all(|(_, change)| change.is_some()), "{found:?}");
        // The removed watch holds no handle on its folder.
        fs::remove_file(old.join("stale.json")).unwrap();
        fs::remove_dir(&old).unwrap();
        assert!(!old.exists());
        rig.end();
    }
}
