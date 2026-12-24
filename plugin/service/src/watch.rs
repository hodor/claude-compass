//! Folder watches that report changed file names to the loop that holds them,
//! waking it through a `mio::Waker`. No thread here wakes unless the system has
//! news. `Folders` keeps the folders that pages hold watched.
//!
//! A watch reports the files of its folder and not those of subfolders. It is
//! `ReadDirectoryChangesW` on Windows, inotify on Linux and FSEvents on macOS.

use std::collections::HashMap;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::SyncSender;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use mio::Waker;

use crate::fault::{self, Context};

/// How long after a watched folder is lost it is watched again, as
/// `REWATCH_SECONDS` of `reviewserve.py`.
const REWATCH: Duration = Duration::from_secs(1);
/// The longest the caller of `Folders` waits to hear that a watch is in place,
/// unless it says otherwise, so that a folder that does not answer holds it up
/// no longer.
const ADD_WAIT: Duration = Duration::from_millis(100);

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
/// first folder held. The folders of a watcher that is gone are lost, and a new
/// one watches them.
pub struct Folders {
    waker: Arc<Waker>,
    watcher: Option<Watcher>,
    held: HashMap<PathBuf, Folder>,
    last_index: usize,
    add_wait: Duration,
}

/// What `Folders` tells of a folder it holds.
#[derive(Clone, Debug, PartialEq)]
pub enum Told {
    /// A file changed; an empty name says that any file may have changed.
    Changed(String),
    /// The watch is over: the folder was removed or cannot be read.
    Lost,
    /// The folder is watched, after a loss or after a watch that failed. A
    /// folder that does not answer in time is told watched, and told lost if
    /// its watch then fails.
    Watched,
}

impl Folders {
    pub fn new(waker: Arc<Waker>) -> Self {
        Self { waker, watcher: None, held: HashMap::new(), last_index: 0, add_wait: ADD_WAIT }
    }

    /// The same folders, for a caller that waits up to `wait` for a watch to be
    /// in place.
    pub fn waiting_up_to(mut self, wait: Duration) -> Self {
        self.add_wait = wait;
        self
    }

    pub fn hold(&mut self, path: &Path) {
        if let Some(folder) = self.held.get_mut(path) {
            folder.holders += 1;
            return;
        }
        let (index, watched) = self.watch(path, Instant::now() + self.add_wait);
        // A folder that is not there yet is expected, and tried again.
        if let Err(error) = &watched
            && error.kind() != io::ErrorKind::NotFound
        {
            fault::report(&format!("watch {}: {error}", path.display()));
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

    /// Watches `path` under a new index, waiting until `by` at most, and returns
    /// the error of a watch that failed by then.
    fn watch(&mut self, path: &Path, by: Instant) -> (usize, io::Result<()>) {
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
        (index, watcher.and_then(|watcher| self.watcher.insert(watcher).add_by(index, path, by)))
    }

    /// Takes what the watches report and tells it: a lost folder is let go and
    /// tried again.
    pub fn take_changes(&mut self, mut tell: impl FnMut(&Path, Told)) {
        let Some(watcher) = &mut self.watcher else {
            return;
        };
        while let Some((index, change)) = watcher.next_change() {
            let Some((path, folder)) = self.held.iter_mut().find(|(_, folder)| folder.index == index) else {
                continue;
            };
            match change {
                Change::File(name) => tell(path, Told::Changed(name)),
                Change::Lost => {
                    watcher.remove(index);
                    if folder.retry_at.is_none() {
                        tell(path, Told::Lost);
                    }
                    folder.retry_at = Some(Instant::now() + REWATCH);
                }
            }
        }
        self.give_up_gone(Instant::now(), &mut tell);
    }

    /// Gives up a watcher that is gone: its watches ended with it, whether or
    /// not it told of them, so each folder is lost and watched anew.
    fn give_up_gone(&mut self, now: Instant, tell: &mut impl FnMut(&Path, Told)) {
        if !self.watcher.as_ref().is_some_and(Watcher::is_gone) {
            return;
        }
        self.watcher = None;
        for (path, folder) in &mut self.held {
            if folder.retry_at.is_none() {
                tell(path, Told::Lost);
                folder.retry_at = Some(now + REWATCH);
            }
        }
    }

    /// Tries the folders whose time to be watched again has come, and tells
    /// which of them are watched.
    pub fn retry(&mut self, now: Instant, mut tell: impl FnMut(&Path, Told)) {
        self.give_up_gone(now, &mut tell);
        let due: Vec<PathBuf> = self
            .held
            .iter()
            .filter(|(_, folder)| folder.retry_at.is_some_and(|at| at <= now))
            .map(|(path, _)| path.clone())
            .collect();
        // The folders tried together share one wait.
        let by = Instant::now() + self.add_wait;
        for path in due {
            let (index, watched) = self.watch(&path, by);
            if let Some(folder) = self.held.get_mut(&path) {
                folder.index = index;
                folder.retry_at = watched.is_err().then(|| now + REWATCH);
                if watched.is_ok() {
                    tell(&path, Told::Watched);
                }
            }
        }
    }

    /// When `retry` next has something to do.
    pub fn next_retry(&self) -> Option<Instant> {
        let stuck = self.watcher.as_ref().and_then(Watcher::gives_up_at);
        self.held.values().filter_map(|folder| folder.retry_at).chain(stuck).min()
    }
}

/// What a watch reports about its folder.
pub enum Change {
    /// A file changed; an empty name says that changes may be missing and any
    /// file may have changed.
    File(String),
    /// The watch is over: the folder was removed or cannot be read.
    Lost,
}

fn lock<T>(held: &Mutex<T>) -> MutexGuard<'_, T> {
    held.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The most folders asked at once, each on a thread of its own. A folder that
/// does not answer keeps its thread.
const FOLDERS_ASKED: usize = 16;

/// A folder whose name starts so never answers in a test build.
#[cfg(test)]
const UNANSWERING: &str = "unanswering";

/// A watch that waits for its folder to answer.
struct Ask {
    index: usize,
    /// Set once its watch was removed.
    cancelled: Arc<AtomicBool>,
    reply: SyncSender<io::Result<()>>,
}

/// The watches that wait, by the folder that is being asked.
#[derive(Clone, Default)]
struct Asking(Arc<Mutex<HashMap<PathBuf, Vec<Ask>>>>);

impl Asking {
    /// Puts `ask` with the thread named `name` that asks `folder`. The first
    /// watch that waits for a folder starts it, and `answer` runs there.
    fn put(
        &self,
        folder: &Path,
        ask: Ask,
        name: &str,
        answer: impl FnOnce(&Path, Asking) + Send + 'static,
    ) -> io::Result<()> {
        let mut folders = lock(&self.0);
        if let Some(waiting) = folders.get_mut(folder) {
            waiting.retain(|ask| !ask.cancelled.load(Ordering::Acquire));
            waiting.push(ask);
            return Ok(());
        }
        if folders.len() >= FOLDERS_ASKED {
            return Err(io::Error::other("too many folders do not answer"));
        }
        let (asking, path) = (self.clone(), folder.to_path_buf());
        fault::spawn(
            name,
            128 * 1024,
            Box::new(move || {
                #[cfg(test)]
                while path.file_name().is_some_and(|name| name.to_string_lossy().starts_with(UNANSWERING)) {
                    std::thread::park();
                }
                answer(&path, asking);
            }),
        )?;
        folders.insert(folder.to_path_buf(), vec![ask]);
        Ok(())
    }

    /// The watches that wait for `folder` and were not removed. A watch put
    /// from here on asks the folder anew.
    fn take(&self, folder: &Path) -> Vec<Ask> {
        let mut waiting = lock(&self.0).remove(folder).unwrap_or_default();
        waiting.retain(|ask| !ask.cancelled.load(Ordering::Acquire));
        waiting
    }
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
    use std::path::Path;
    use std::ptr::{null, null_mut};
    use std::sync::Arc;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, SyncSender, channel, sync_channel};
    use std::thread::JoinHandle;
    use std::time::Instant;

    use mio::Waker;

    use super::{Ask, Asking, Change, Context, fault};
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
        /// A folder that was opened, or why it was not; `cancelled` once its
        /// watch was removed.
        Add {
            index: usize,
            folder: io::Result<Folder>,
            cancelled: Arc<AtomicBool>,
            reply: SyncSender<io::Result<()>>,
        },
        Remove {
            index: usize,
        },
        Stop,
    }

    /// An open folder, closed when it is dropped.
    struct Folder(HANDLE);

    // SAFETY: a file handle may be used and closed from any thread.
    unsafe impl Send for Folder {}

    impl Drop for Folder {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }

    impl Folder {
        fn open(folder: &Path) -> io::Result<Self> {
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
            if handle == INVALID_HANDLE_VALUE { Err(io::Error::last_os_error()) } else { Ok(Self(handle)) }
        }

        /// The handle, which the caller now closes.
        fn into_raw(self) -> HANDLE {
            let handle = self.0;
            std::mem::forget(self);
            handle
        }
    }

    /// Wakes the watch thread for a command of its queue.
    fn post(port: usize) -> io::Result<()> {
        let posted = unsafe { PostQueuedCompletionStatus(port as HANDLE, 0, COMMAND, null()) };
        if posted == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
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
        /// The cancel mark of each watch asked for.
        asked: HashMap<usize, Arc<AtomicBool>>,
        pub(super) asking: Asking,
        /// Set when the watch thread has ended.
        gone: Arc<AtomicBool>,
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
            let gone = Arc::new(AtomicBool::new(false));
            let ended = Arc::clone(&gone);
            let thread = fault::spawn(
                "watch",
                128 * 1024,
                Box::new(move || serve(port as HANDLE, command_queue, change_queue, waker, &ended)),
            )?;
            let (asked, asking) = (HashMap::new(), Asking::default());
            Ok(Self { port, commands, changes, thread: Some(thread), asked, asking, gone })
        }

        fn send(&self, command: Command) -> io::Result<()> {
            self.commands.send(command).map_err(|_| io::Error::other("the watch thread is gone"))?;
            post(self.port)
        }

        /// Watches `folder`, and waits until `by` at most for the watch to be in
        /// place: its error then is returned. A watch that is not in place by
        /// then is put there when the folder answers, and reported lost if it
        /// fails.
        pub fn add_by(&mut self, index: usize, folder: &Path, by: Instant) -> io::Result<()> {
            let cancelled = Arc::new(AtomicBool::new(false));
            self.asked.insert(index, Arc::clone(&cancelled));
            let added = self.ask(index, folder, cancelled, by);
            if added.is_err() {
                self.asked.remove(&index);
            }
            added
        }

        /// Has `folder` opened and its watch put in place.
        fn ask(&self, index: usize, folder: &Path, cancelled: Arc<AtomicBool>, by: Instant) -> io::Result<()> {
            // The thread's send succeeds only while this call waits for it.
            let (reply, answer) = sync_channel(0);
            let (commands, port) = (self.commands.clone(), self.port);
            self.asking.put(folder, Ask { index, cancelled, reply }, "open", move |path, asking| {
                let mut opened = Some(Folder::open(path));
                for Ask { index, cancelled, reply } in asking.take(path) {
                    // Each watch owns a handle.
                    let folder = opened.take().unwrap_or_else(|| Folder::open(path));
                    if commands.send(Command::Add { index, folder, cancelled, reply }).is_ok() {
                        let _ = post(port);
                    }
                }
            })?;
            match answer.recv_timeout(by.saturating_duration_since(Instant::now())) {
                Ok(done) => done,
                Err(RecvTimeoutError::Timeout) => Ok(()),
                Err(RecvTimeoutError::Disconnected) => Err(io::Error::other("the watch thread is gone")),
            }
        }

        /// Stops the watch of `index` and closes its folder handle.
        pub fn remove(&mut self, index: usize) {
            if let Some(cancelled) = self.asked.remove(&index) {
                cancelled.store(true, Ordering::Release);
            }
            let _ = self.send(Command::Remove { index });
        }

        pub fn next_change(&mut self) -> Option<(usize, Change)> {
            self.changes.try_recv().ok()
        }

        /// Whether the watch thread has ended, so nothing is watched any more.
        pub fn is_gone(&self) -> bool {
            self.gone.load(Ordering::Acquire)
        }

        /// The watch thread works on folders that are open, so no time limit
        /// runs.
        pub fn gives_up_at(&self) -> Option<Instant> {
            None
        }

        /// The watches asked for and not removed.
        #[cfg(test)]
        pub fn asked(&self) -> usize {
            self.asked.len()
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

    /// Starts the watch of the open `folder`.
    fn start(port: HANDLE, key: usize, index: usize, folder: Folder) -> io::Result<Box<Watch>> {
        let handle = folder.into_raw();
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

    /// The watch thread. When its loop fails or panics, each watched folder is
    /// reported lost and closed, so that nothing stays open.
    fn serve(
        port: HANDLE,
        commands: Receiver<Command>,
        changes: Sender<(usize, Change)>,
        waker: Arc<Waker>,
        gone: &AtomicBool,
    ) {
        let mut watches: HashMap<usize, Box<Watch>> = HashMap::new();
        let stopped = fault::guard(Context::Service, || run(port, &commands, &changes, &waker, &mut watches));
        // A command sent from here on fails, so its sender knows.
        drop(commands);
        gone.store(true, Ordering::Release);
        if stopped == Some(true) {
            return;
        }
        for watch in watches.values().filter(|w| !w.closing) {
            let _ = changes.send((watch.index, Change::Lost));
        }
        for watch in watches.values().filter(|w| !w.closing) {
            unsafe { CloseHandle(watch.handle) };
        }
        // A pending read may still write into its buffer.
        std::mem::forget(watches);
        let _ = waker.wake();
    }

    /// Serves `commands` and the changes of `watches` until told to stop, and
    /// then returns true; false when the completion port fails.
    fn run(
        port: HANDLE,
        commands: &Receiver<Command>,
        changes: &Sender<(usize, Change)>,
        waker: &Waker,
        watches: &mut HashMap<usize, Box<Watch>>,
    ) -> bool {
        let mut next_key = COMMAND + 1;
        let mut stopping = false;
        // A watch stays until its pending read has completed, so a stop waits
        // for each one before its buffer is freed.
        while !(stopping && watches.is_empty()) {
            let (mut length, mut key, mut overlapped) = (0u32, 0usize, null_mut());
            let ok = unsafe { GetQueuedCompletionStatus(port, &mut length, &mut key, &mut overlapped, u32::MAX) };
            if ok == 0 && overlapped.is_null() {
                fault::report(&format!("watch: {}", io::Error::last_os_error()));
                return false;
            }
            if key == COMMAND {
                while let Ok(command) = commands.try_recv() {
                    match command {
                        Command::Add { index, folder, cancelled, reply } => {
                            let wanted = !stopping && !cancelled.load(Ordering::Acquire);
                            let result = folder.and_then(|folder| {
                                if wanted {
                                    watches.insert(next_key, start(port, next_key, index, folder)?);
                                    next_key += 1;
                                }
                                Ok(())
                            });
                            let failed = result.is_err();
                            if reply.send(result).is_err() && wanted {
                                // With no caller left, changes made since it read the folder may be missing.
                                let late = if failed { Change::Lost } else { Change::File(String::new()) };
                                let _ = changes.send((index, late));
                                let _ = waker.wake();
                            }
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
                    fault::inject::at_change(&name);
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
        true
    }
}

/// inotify on Linux and FSEvents on macOS, through the `notify` crate. A folder
/// is watched by its resolved path, which is the path the system's events name,
/// so a folder held by two paths has one system watch. A thread of its own
/// resolves each folder, so one that does not answer holds up no other, and one
/// thread looks at the folders that events name, so `notify`'s thread waits on
/// none.
#[cfg(not(windows))]
mod portable {
    use std::collections::HashMap;
    use std::collections::hash_map::Entry;
    use std::io;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, SyncSender, TryRecvError, channel, sync_channel};
    use std::sync::{Arc, Mutex};
    use std::thread::JoinHandle;
    use std::time::{Duration, Instant};

    use mio::Waker;

    use super::{ADD_WAIT, Ask, Asking, Change, Context, fault, lock};
    use notify::event::ModifyKind;
    use notify::{EventHandler, EventKind, RecommendedWatcher, RecursiveMode, Watcher as _};

    /// How long a call to the system's watcher, or a look at a folder, may take
    /// before the watcher counts as gone. `notify` waits for its own thread
    /// without a limit, and FSEvents stops the one stream of all folders while
    /// it adds or removes one, so a call that hangs leaves folders unwatched; a
    /// look that hangs holds up the news that waits for the looking thread.
    const STUCK: Duration = Duration::from_secs(5);

    /// Since when a call or a look that runs has run.
    type Calling = Arc<Mutex<Option<Instant>>>;

    /// The path the system's events name `folder` by.
    fn resolve(folder: &Path) -> io::Result<PathBuf> {
        let folder = folder.canonicalize()?;
        if folder.is_dir() { Ok(folder) } else { Err(io::Error::new(io::ErrorKind::NotADirectory, "not a folder")) }
    }

    /// The indexes of the watches of each watched folder, by its resolved path.
    type Known = Arc<Mutex<HashMap<PathBuf, Vec<usize>>>>;

    enum Command {
        /// A folder that was resolved, or why it was not; `cancelled` once its
        /// watch was removed.
        Add {
            index: usize,
            folder: io::Result<PathBuf>,
            cancelled: Arc<AtomicBool>,
            reply: SyncSender<io::Result<()>>,
        },
        Remove {
            index: usize,
            done: SyncSender<()>,
        },
        Stop,
    }

    /// What news of a path says to the watches. `notify`'s thread tells it, or
    /// the looking thread when a folder has to be looked at.
    #[derive(Clone)]
    struct Reader {
        known: Known,
        changes: Sender<(usize, Change)>,
        waker: Arc<Waker>,
        /// Whether one event can tell of several changes of a path, as the
        /// flags of FSEvents do.
        merged: bool,
        /// Since when the look that runs has run.
        looking: Calling,
    }

    impl Reader {
        /// Tells what an event of `path` says, `ends` when it can end the path
        /// and `watched` when the path is a watched folder.
        fn tell(&self, path: &Path, ends: bool, watched: bool) {
            // The folder itself is over, and the folders under it went with it.
            // Where the flags are merged, a removal or a rename can be told of a
            // folder that is there again. A folder is looked at with no lock
            // held.
            let over = watched && ((ends && !self.merged) || !self.is_there(path));
            // The folder is there, and one held under it may not be.
            let under: Vec<PathBuf> = if watched && ends && !over {
                lock(&self.known).keys().filter(|folder| folder.starts_with(path)).cloned().collect()
            } else {
                Vec::new()
            };
            let looked: Vec<(bool, PathBuf)> =
                under.into_iter().map(|folder| (self.is_there(&folder), folder)).collect();
            let mut known = lock(&self.known);
            if over {
                known.retain(|folder, indexes| {
                    let gone = folder.starts_with(path);
                    if gone {
                        for &index in indexes.iter() {
                            let _ = self.changes.send((index, Change::Lost));
                        }
                    }
                    !gone
                });
            }
            for (there, folder) in looked {
                if there {
                    for &index in known.get(&folder).into_iter().flatten() {
                        let _ = self.changes.send((index, Change::File(String::new())));
                    }
                } else {
                    for index in known.remove(&folder).unwrap_or_default() {
                        let _ = self.changes.send((index, Change::Lost));
                    }
                }
            }
            let indexes = path.parent().and_then(|folder| known.get(folder));
            if let (Some(indexes), Some(name)) = (indexes, path.file_name()) {
                let name = name.to_string_lossy();
                fault::inject::at_change(&name);
                for &index in indexes {
                    let _ = self.changes.send((index, Change::File(name.clone().into_owned())));
                }
            }
        }

        /// Whether `folder` is there. A folder that does not answer holds this
        /// up, so it runs under the time limit.
        fn is_there(&self, folder: &Path) -> bool {
            *lock(&self.looking) = Some(Instant::now());
            // The loop wakes and learns when this look counts as hung.
            let _ = self.waker.wake();
            #[cfg(all(test, target_os = "linux"))]
            hang_on(folder, UNLOOKABLE);
            let there = folder.is_dir();
            *lock(&self.looking) = None;
            there
        }
    }

    /// News of a path that waits for the looking thread.
    struct Look {
        path: PathBuf,
        ends: bool,
        /// The watched folders this news is of.
        folders: Vec<PathBuf>,
    }

    /// How much news of each folder waits for the looking thread.
    type Waiting = Arc<Mutex<HashMap<PathBuf, usize>>>;

    /// What the system watcher's events go to. It is owned by the system
    /// watcher, so it is dropped when that watcher ends, on Linux also when the
    /// watcher's thread ends. It runs on that thread, which `notify` waits for,
    /// so it looks at no folder: news that takes a look, and the news of its
    /// folders that follows, goes to the looking thread in its order.
    struct Teller {
        reader: Reader,
        looks: Sender<Look>,
        waiting: Waiting,
        gone: Arc<AtomicBool>,
    }

    impl Teller {
        /// Starts the looking thread, which ends after the teller.
        fn new(reader: Reader, gone: Arc<AtomicBool>) -> io::Result<Self> {
            let (looks, queued) = channel::<Look>();
            let waiting = Waiting::default();
            let (looker, told) = (reader.clone(), Arc::clone(&waiting));
            fault::spawn(
                "look",
                fault::WIDE_STACK,
                Box::new(move || {
                    for Look { path, ends, folders } in queued {
                        let tell = || {
                            let watched = lock(&looker.known).contains_key(&path);
                            looker.tell(&path, ends, watched);
                        };
                        if fault::guard(Context::Service, tell).is_none() {
                            tell_any_file(&looker.known, &looker.changes, None);
                        }
                        let mut waiting = lock(&told);
                        for folder in folders {
                            if let Entry::Occupied(mut count) = waiting.entry(folder) {
                                *count.get_mut() -= 1;
                                if *count.get() == 0 {
                                    count.remove();
                                }
                            }
                        }
                        drop(waiting);
                        let _ = looker.waker.wake();
                    }
                }),
            )?;
            Ok(Self { reader, looks, waiting, gone })
        }

        fn tell(&self, event: &notify::Event) {
            if event.need_rescan() {
                // The system dropped records: any watched folder may have
                // changed. `notify` passes on no FSEvents record of an overflow
                // that names a parent of the watched folders.
                tell_any_file(&self.reader.known, &self.reader.changes, None);
                // inotify may have dropped the end of a folder, so each is
                // watched anew.
                if !self.reader.merged {
                    for index in lock(&self.reader.known).drain().flat_map(|(_, indexes)| indexes) {
                        let _ = self.reader.changes.send((index, Change::Lost));
                    }
                }
            }
            let renamed = matches!(event.kind, EventKind::Modify(ModifyKind::Name(_)));
            let ends = event.kind.is_remove() || renamed;
            for path in &event.paths {
                let known = lock(&self.reader.known);
                let watched = known.contains_key(path);
                // The watched folders this news is of: the path with those
                // under it, and the folder it is in.
                let mut folders: Vec<PathBuf> = if watched {
                    known.keys().filter(|folder| folder.starts_with(path)).cloned().collect()
                } else {
                    Vec::new()
                };
                folders.extend(path.parent().filter(|folder| known.contains_key(*folder)).map(Path::to_path_buf));
                drop(known);
                // A watched folder is looked at unless the event alone says
                // that it is over.
                let look = watched && (self.reader.merged || !ends);
                let mut waiting = lock(&self.waiting);
                if look || folders.iter().any(|folder| waiting.contains_key(folder)) {
                    for folder in &folders {
                        *waiting.entry(folder.clone()).or_default() += 1;
                    }
                    let _ = self.looks.send(Look { path: path.clone(), ends, folders });
                } else {
                    drop(waiting);
                    self.reader.tell(path, ends, watched);
                }
            }
        }
    }

    impl EventHandler for Teller {
        fn handle_event(&mut self, event: notify::Result<notify::Event>) {
            let Ok(event) = event else { return };
            if matches!(event.kind, EventKind::Access(_)) {
                return;
            }
            #[cfg(all(test, target_os = "linux"))]
            if event.paths.iter().any(|path| path.ends_with(DEADLY)) {
                *lock(&DIED_ON) = std::thread::current().name().map(str::to_string);
                panic!("the test ends notify's thread");
            }
            if fault::guard(Context::Service, || self.tell(&event)).is_none() {
                // The event is half told: any watched folder may have changed.
                tell_any_file(&self.reader.known, &self.reader.changes, None);
            }
            let _ = self.reader.waker.wake();
        }
    }

    impl Drop for Teller {
        /// Nothing is watched any more.
        fn drop(&mut self) {
            self.gone.store(true, Ordering::Release);
            let _ = self.reader.waker.wake();
        }
    }

    /// Folders whose watch, or whose removal, never returns in a test build.
    #[cfg(all(test, target_os = "linux"))]
    pub const NEVER_WATCHED: &str = "watch-never-returns";
    #[cfg(all(test, target_os = "linux"))]
    pub const NEVER_UNWATCHED: &str = "removal-never-returns";
    /// A folder that a look never returns from in a test build.
    #[cfg(all(test, target_os = "linux"))]
    pub const UNLOOKABLE: &str = "look-never-returns";

    #[cfg(all(test, target_os = "linux"))]
    fn hang_on(folder: &Path, name: &str) {
        while folder.ends_with(name) {
            std::thread::park();
        }
    }

    /// A file whose change ends `notify`'s thread in a test build, and the name
    /// of the thread it ended.
    #[cfg(all(test, target_os = "linux"))]
    pub const DEADLY: &str = "ends-notify-thread";
    #[cfg(all(test, target_os = "linux"))]
    pub static DIED_ON: Mutex<Option<String>> = Mutex::new(None);

    /// Says of each watch but `except` that any file of its folder may have
    /// changed.
    fn tell_any_file(known: &Known, changes: &Sender<(usize, Change)>, except: Option<usize>) {
        for &index in lock(known).values().flatten().filter(|&&index| Some(index) != except) {
            let _ = changes.send((index, Change::File(String::new())));
        }
    }

    /// The system's watcher and the watches asked of it, held by the watch
    /// thread, which alone waits on a folder that does not answer.
    struct System {
        inner: RecommendedWatcher,
        known: Known,
        /// The resolved folder of each watch that was put in place and not
        /// removed.
        placed: HashMap<usize, PathBuf>,
        changes: Sender<(usize, Change)>,
        waker: Arc<Waker>,
        /// Set when the system's watcher does not run any more.
        stopped: bool,
        calling: Calling,
    }

    impl System {
        /// Watches the resolved `folder`.
        fn add(&mut self, index: usize, folder: PathBuf) -> io::Result<()> {
            {
                let mut known = lock(&self.known);
                if let Some(indexes) = known.get_mut(&folder) {
                    indexes.push(index);
                    self.placed.insert(index, folder);
                    return Ok(());
                }
                // The folder is known before the watch starts, so no event is dropped.
                known.insert(folder.clone(), vec![index]);
            }
            // A system watch left from a lost folder of this path ends first.
            if self.placed.values().any(|held| *held == folder) {
                self.unwatch(&folder);
            }
            let watched = self.timed(|inner| {
                #[cfg(all(test, target_os = "linux"))]
                hang_on(&folder, NEVER_WATCHED);
                inner.watch(&folder, RecursiveMode::NonRecursive)
            });
            match watched {
                Ok(()) => {
                    self.tell_restart(Some(index));
                    self.placed.insert(index, folder);
                    Ok(())
                }
                Err(error) => {
                    lock(&self.known).remove(&folder);
                    self.unwatch(&folder);
                    self.tell_restart(None);
                    Err(io::Error::other(error))
                }
            }
        }

        fn remove(&mut self, index: usize) {
            let Some(folder) = self.placed.remove(&index) else {
                return;
            };
            {
                let mut known = lock(&self.known);
                if let Some(indexes) = known.get_mut(&folder) {
                    indexes.retain(|&held| held != index);
                    if !indexes.is_empty() {
                        return;
                    }
                    known.remove(&folder);
                } else if self.placed.values().any(|held| *held == folder) {
                    return;
                }
            }
            self.unwatch(&folder);
            self.tell_restart(None);
        }

        /// Makes `call` to the system's watcher under its time limit. The loop
        /// wakes and learns when the call counts as hung.
        fn timed<T>(&mut self, call: impl FnOnce(&mut RecommendedWatcher) -> T) -> T {
            *lock(&self.calling) = Some(Instant::now());
            let _ = self.waker.wake();
            let done = call(&mut self.inner);
            *lock(&self.calling) = None;
            done
        }

        /// Ends the system watch of `folder`. A failure other than a watch that
        /// is not there says that the system's watcher does not run any more.
        fn unwatch(&mut self, folder: &Path) {
            let removed = self.timed(|inner| {
                #[cfg(all(test, target_os = "linux"))]
                hang_on(folder, NEVER_UNWATCHED);
                inner.unwatch(folder)
            });
            if let Err(error) = removed
                && !matches!(error.kind, notify::ErrorKind::WatchNotFound)
            {
                fault::report(&format!("unwatch {}: {error}", folder.display()));
                self.stopped = true;
            }
        }

        /// On macOS, says of each watch but `except` that any file may have
        /// changed: FSEvents covers all the folders with one stream, which
        /// starts anew when a folder joins or leaves it, and what changes in
        /// between is not told.
        fn tell_restart(&self, except: Option<usize>) {
            if cfg!(target_os = "macos") {
                tell_any_file(&self.known, &self.changes, except);
                let _ = self.waker.wake();
            }
        }

        /// Does `commands` in their order until told to stop or the system's
        /// watcher stops running.
        fn serve(&mut self, commands: &Receiver<Command>) {
            for command in commands {
                match command {
                    Command::Add { index, folder, cancelled, reply } => {
                        let wanted = !cancelled.load(Ordering::Acquire);
                        let watched = folder.and_then(|folder| if wanted { self.add(index, folder) } else { Ok(()) });
                        let failed = watched.is_err();
                        if reply.send(watched).is_err() && wanted {
                            // With no caller left, changes made since it read the folder may be missing.
                            let late = if failed { Change::Lost } else { Change::File(String::new()) };
                            let _ = self.changes.send((index, late));
                            let _ = self.waker.wake();
                        }
                    }
                    Command::Remove { index, done } => {
                        self.remove(index);
                        let _ = done.send(());
                    }
                    Command::Stop => return,
                }
                if self.stopped {
                    return;
                }
            }
        }
    }

    pub struct Watcher {
        commands: Sender<Command>,
        changes: Receiver<(usize, Change)>,
        thread: JoinHandle<()>,
        /// Set when the system's watcher has ended.
        gone: Arc<AtomicBool>,
        /// The end of the latest removal that was not over when `remove`
        /// returned.
        late: Option<Receiver<()>>,
        /// The cancel mark of each watch asked for.
        asked: HashMap<usize, Arc<AtomicBool>>,
        pub(super) asking: Asking,
        calling: Calling,
        looking: Calling,
    }

    impl Drop for Watcher {
        /// Ends the watch thread, which is not waited for: it may wait on a
        /// folder that does not answer.
        fn drop(&mut self) {
            let _ = self.commands.send(Command::Stop);
        }
    }

    impl Watcher {
        pub fn new(waker: Arc<Waker>) -> io::Result<Self> {
            let known = Known::default();
            let gone = Arc::new(AtomicBool::new(false));
            let (queue, changes) = channel();
            let (commands, command_queue) = channel();
            let looking = Calling::default();
            let reader = Reader {
                known: Arc::clone(&known),
                changes: queue.clone(),
                waker: Arc::clone(&waker),
                merged: cfg!(target_os = "macos"),
                looking: Arc::clone(&looking),
            };
            let teller = Teller::new(reader, Arc::clone(&gone))?;
            let ended = Arc::clone(&gone);
            let inner = notify::recommended_watcher(teller).map_err(io::Error::other)?;
            let (placed, calling) = (HashMap::new(), Calling::default());
            let timer = Arc::clone(&calling);
            let mut system = System { inner, known, placed, changes: queue, waker, stopped: false, calling: timer };
            let thread = fault::spawn(
                "watch",
                fault::WIDE_STACK,
                Box::new(move || {
                    fault::guard(Context::Service, || system.serve(&command_queue));
                    // A command sent from here on fails, so its sender knows.
                    drop(command_queue);
                    ended.store(true, Ordering::Release);
                    let _ = system.waker.wake();
                    // `notify` panics on dropping a watcher whose own thread died.
                    fault::guard(Context::Service, move || drop(system));
                }),
            )?;
            let (asked, asking) = (HashMap::new(), Asking::default());
            Ok(Self { commands, changes, thread, gone, late: None, asked, asking, calling, looking })
        }

        /// Watches `folder`, and waits until `by` at most for the watch to be in
        /// place: its error then is returned. A watch that is not in place by
        /// then is put there when the folder answers, and reported lost if it
        /// fails.
        pub fn add_by(&mut self, index: usize, folder: &Path, by: Instant) -> io::Result<()> {
            let cancelled = Arc::new(AtomicBool::new(false));
            self.asked.insert(index, Arc::clone(&cancelled));
            let added = self.ask(index, folder, cancelled, by);
            if added.is_err() {
                self.asked.remove(&index);
            }
            added
        }

        /// Has `folder` resolved and its watch put in place.
        fn ask(&self, index: usize, folder: &Path, cancelled: Arc<AtomicBool>, by: Instant) -> io::Result<()> {
            // The watch thread's send succeeds only while this call waits for it.
            let (reply, answer) = sync_channel(0);
            let commands = self.commands.clone();
            self.asking.put(folder, Ask { index, cancelled, reply }, "resolve", move |path, asking| {
                let found = resolve(path);
                for Ask { index, cancelled, reply } in asking.take(path) {
                    let folder = match &found {
                        Ok(folder) => Ok(folder.clone()),
                        Err(error) => Err(io::Error::new(error.kind(), error.to_string())),
                    };
                    let _ = commands.send(Command::Add { index, folder, cancelled, reply });
                }
            })?;
            match answer.recv_timeout(by.saturating_duration_since(Instant::now())) {
                Ok(done) => done,
                Err(RecvTimeoutError::Timeout) => Ok(()),
                Err(RecvTimeoutError::Disconnected) => Err(io::Error::other("the watch thread is gone")),
            }
        }

        /// Stops the watch of `index`. On macOS, where that starts the one
        /// stream of all the folders anew, it waits up to `ADD_WAIT` for the
        /// watch to have ended, so that a change made next to another folder is
        /// told. A thread still busy with an earlier removal is not waited for.
        pub fn remove(&mut self, index: usize) {
            if let Some(cancelled) = self.asked.remove(&index) {
                cancelled.store(true, Ordering::Release);
            }
            let (done, ended) = sync_channel(1);
            if self.commands.send(Command::Remove { index, done }).is_err() || !cfg!(target_os = "macos") {
                return;
            }
            let busy = self.late.take().is_some_and(|late| late.try_recv() == Err(TryRecvError::Empty));
            if busy || ended.recv_timeout(ADD_WAIT) == Err(RecvTimeoutError::Timeout) {
                self.late = Some(ended);
            }
        }

        pub fn next_change(&mut self) -> Option<(usize, Change)> {
            self.changes.try_recv().ok()
        }

        /// Whether the watch thread or the system's watcher has ended, or a
        /// call to the system's watcher or a look has run past its time, so the
        /// watcher is of no more use.
        pub fn is_gone(&self) -> bool {
            let stuck = self.gives_up_at().is_some_and(|at| at <= Instant::now());
            stuck || self.gone.load(Ordering::Acquire) || self.thread.is_finished()
        }

        /// When the call or the look that runs counts as hung.
        pub fn gives_up_at(&self) -> Option<Instant> {
            let running = [&self.calling, &self.looking].into_iter().filter_map(|since| *lock(since));
            running.min().map(|since| since + STUCK)
        }

        /// The watches asked for and not removed.
        #[cfg(test)]
        pub fn asked(&self) -> usize {
            self.asked.len()
        }
    }

    #[cfg(test)]
    mod tests {
        use std::fs;
        use std::sync::mpsc::channel;

        use mio::{Poll, Token};
        use notify::event::{Flag, RemoveKind, RenameMode};

        use super::*;

        fn scratch(name: &str) -> PathBuf {
            let root = std::env::temp_dir().join(format!("crs-teller-{name}-{}", std::process::id()));
            fs::create_dir_all(root.join("held/under")).unwrap();
            root
        }

        /// What a `Teller` that knows watch `n` of each `folders[n]` says of `event`, as `(watch, name)`, a lost
        /// watch with no name, and the folders it still knows.
        fn told(merged: bool, folders: &[&Path], event: notify::Event) -> (Vec<(usize, Option<String>)>, usize) {
            let poll = Poll::new().unwrap();
            let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
            let known = Known::default();
            for (index, folder) in folders.iter().enumerate() {
                lock(&known).insert(folder.to_path_buf(), vec![index]);
            }
            let (changes, received) = channel();
            let reader = Reader { known: Arc::clone(&known), changes, waker, merged, looking: Calling::default() };
            let mut teller = Teller::new(reader, Arc::default()).unwrap();
            teller.handle_event(Ok(event));
            // The looking thread then ends, and the changes with it.
            drop(teller);
            let mut found: Vec<(usize, Option<String>)> = received
                .iter()
                .map(|(index, change)| match change {
                    Change::File(name) => (index, Some(name)),
                    Change::Lost => (index, None),
                })
                .collect();
            found.sort();
            let left = lock(&known).len();
            (found, left)
        }

        fn any(index: usize) -> (usize, Option<String>) {
            (index, Some(String::new()))
        }

        #[test]
        fn a_removal_or_rename_told_of_a_folder_that_is_there_loses_it_only_where_the_flags_are_not_merged() {
            let root = scratch("merged");
            let (held, under) = (root.join("held"), root.join("held/under"));
            let kinds = [EventKind::Remove(RemoveKind::Folder), EventKind::Modify(ModifyKind::Name(RenameMode::Any))];
            for kind in kinds {
                let event = || notify::Event::new(kind).add_path(held.clone());
                assert_eq!(told(true, &[&held, &under], event()), (vec![any(0), any(1)], 2), "{kind:?}");
                assert_eq!(told(false, &[&held, &under], event()), (vec![(0, None), (1, None)], 0), "{kind:?}");
            }
            let away = root.join("away");
            let event = notify::Event::new(kinds[0]).add_path(away.clone());
            assert_eq!(told(true, &[&away], event), (vec![(0, None)], 0), "a folder that is not there");
            let _ = fs::remove_dir_all(&root);
        }

        #[test]
        fn after_dropped_records_each_folder_is_watched_anew_where_the_flags_are_not_merged() {
            let root = scratch("rescan");
            let held = root.join("held");
            let event = || notify::Event::new(EventKind::Other).set_flag(Flag::Rescan);
            assert_eq!(told(false, &[&held], event()), (vec![(0, None), any(0)], 0));
            assert_eq!(told(true, &[&held], event()), (vec![any(0)], 1));
            let _ = fs::remove_dir_all(&root);
        }

        #[test]
        fn a_folder_held_under_one_that_is_there_again_is_lost_when_it_is_gone() {
            let root = scratch("under");
            let (held, gone) = (root.join("held"), root.join("held/gone"));
            let event = notify::Event::new(EventKind::Remove(RemoveKind::Folder)).add_path(held.clone());
            assert_eq!(told(true, &[&held, &gone], event), (vec![any(0), (1, None)], 1));
            let _ = fs::remove_dir_all(&root);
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

    #[cfg(target_os = "linux")]
    use super::{ADD_WAIT, Told, portable};
    use super::{Change, FOLDERS_ASKED, Folders, REWATCH, UNANSWERING, Watcher, lock};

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

        /// Watches `folder`, and returns once the watch is in place or refused.
        fn add(&mut self, index: usize, folder: &Path) -> std::io::Result<()> {
            self.watcher.add_by(index, folder, Instant::now() + LONG)
        }

        fn folder(&self, name: &str) -> PathBuf {
            let folder = self.root.join(name);
            fs::create_dir_all(&folder).unwrap();
            folder
        }

        /// The changes that arrive until each of `wanted` is among them, and for
        /// `SHORT` after that, the loop woken for each; a lost watch reads as
        /// `None`.
        fn collect(&mut self, wanted: &[(usize, Option<&str>)]) -> Vec<(usize, Option<String>)> {
            let mut end = Instant::now() + LONG;
            let mut is_complete = false;
            let mut events = Events::with_capacity(8);
            let mut found = Vec::new();
            loop {
                let is_wanted = |&(index, name): &(usize, Option<&str>)| has(&found, index, name);
                if !is_complete && wanted.iter().all(is_wanted) {
                    (is_complete, end) = (true, Instant::now() + SHORT);
                }
                let Some(left) = end.checked_duration_since(Instant::now()) else {
                    return found;
                };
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
        }

        fn end(self) {
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    /// How long a change that must not come is listened for.
    const SHORT: Duration = Duration::from_millis(700);
    /// The longest a computer under load takes for what must come.
    const LONG: Duration = Duration::from_secs(30);

    fn write(folder: &Path, name: &str) {
        fs::write(folder.join(name), "x").unwrap();
    }

    fn has(found: &[(usize, Option<String>)], index: usize, name: Option<&str>) -> bool {
        found.iter().any(|(held, change)| *held == index && change.as_deref() == name)
    }

    fn named(found: &[(usize, Option<String>)], index: usize, name: &str) -> bool {
        has(found, index, Some(name))
    }

    #[test]
    fn dropping_the_watcher_ends_its_thread() {
        let poll = Poll::new().unwrap();
        let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
        let root = std::env::temp_dir().join(format!("crs-watch-drop-{}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        let mut watcher = Watcher::new(Arc::clone(&waker)).unwrap();
        watcher.add_by(1, &root, Instant::now() + LONG).unwrap();
        write(&root, "last.json");
        drop(watcher);
        // Each thread of the watcher holds a share of the waker until it returns.
        let end = Instant::now() + LONG;
        while Arc::strong_count(&waker) > 1 && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(Arc::strong_count(&waker), 1, "a thread of the watcher still runs");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn a_folder_that_cannot_be_watched_is_an_error_and_the_next_watch_works() {
        let mut rig = Rig::new("refused");
        let good = rig.folder("good");
        assert!(rig.add(1, &rig.root.join("missing")).is_err(), "a missing folder");
        if cfg!(windows) {
            write(&rig.root, "plain.txt");
            assert!(rig.add(1, &rig.root.join("plain.txt")).is_err(), "a file");
        }
        rig.add(2, &good).unwrap();
        write(&good, "after.json");
        let found = rig.collect(&[(2, Some("after.json"))]);
        assert!(named(&found, 2, "after.json"), "{found:?}");
        assert!(found.iter().all(|(index, change)| *index == 2 && change.is_some()), "{found:?}");
        rig.end();
    }

    #[test]
    fn each_change_is_reported_by_file_name_under_its_folder() {
        let mut rig = Rig::new("names");
        let (first, second) = (rig.folder("first"), rig.folder("jardim de verão"));
        rig.add(1, &first).unwrap();
        rig.add(2, &second).unwrap();
        write(&first, "a.json");
        write(&second, "verão.json");
        let found = rig.collect(&[(1, Some("a.json")), (2, Some("verão.json"))]);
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
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap())).waiting_up_to(LONG);
        folders.hold(&first);
        // The thread is left to reach its wait.
        std::thread::sleep(Duration::from_millis(100));
        folders.watcher.as_mut().unwrap().break_port();
        let end = Instant::now() + LONG;
        while !folders.watcher.as_ref().unwrap().is_gone() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(folders.watcher.as_ref().unwrap().is_gone(), "the watch thread still runs");

        // The next need replaces the watcher, before any loss was taken from it.
        folders.hold(&second);
        folders.retry(Instant::now(), |_, _| {});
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
        let end = Instant::now() + LONG;
        while fs::rename(&outer, &moved).is_err() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(moved.exists(), "a handle of the failed thread is still open");
        rig.end();
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_notify_thread_that_dies_leaves_the_process_running_and_its_folders_are_watched_again() {
        let rig = Rig::new("notify-dies");
        let (first, second, third) = (rig.folder("first"), rig.folder("second"), rig.folder("third"));
        let poll = Poll::new().unwrap();
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap())).waiting_up_to(LONG);
        for folder in [&first, &second, &third] {
            folders.hold(folder);
        }
        // What `folders` tells, taken until `wanted` is among it `count` times.
        let wait = |folders: &mut Folders, wanted: Told, count: usize| {
            let end = Instant::now() + LONG;
            let mut told = 0;
            while told < count && Instant::now() < end {
                std::thread::sleep(Duration::from_millis(10));
                folders.take_changes(|_, news| told += usize::from(news == wanted));
            }
            told
        };
        write(&first, portable::DEADLY);
        let end = Instant::now() + LONG;
        while portable::DIED_ON.lock().unwrap().is_none() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
        }
        // The watch thread meets the dead watcher while it gives a folder up.
        folders.release(&third);
        assert_eq!(wait(&mut folders, Told::Lost, 2), 2, "each folder is told lost once");
        let died_on = portable::DIED_ON.lock().unwrap().clone();
        assert!(!crate::fault::ends_process(died_on.as_deref()), "{died_on:?} would end the service");

        folders.retry(Instant::now() + REWATCH, |_, _| {});
        assert_eq!(folders.next_retry(), None, "a folder is left unwatched");
        write(&first, "after.json");
        // One write can be reported as more than one change.
        assert!(wait(&mut folders, Told::Changed("after.json".to_string()), 1) >= 1, "the write is not told");
        rig.end();
    }

    #[test]
    fn a_folder_that_stays_missing_leaves_nothing_behind_however_often_it_is_tried() {
        let rig = Rig::new("missing");
        let poll = Poll::new().unwrap();
        let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
        let mut folders = Folders::new(waker).waiting_up_to(LONG);
        folders.hold(&rig.root.join("not-there"));
        let mut at = Instant::now();
        for _ in 0..20 {
            at += 2 * REWATCH;
            folders.retry(at, |_, _| panic!("a missing folder is told watched"));
        }
        assert_eq!(folders.watcher.as_ref().unwrap().asked(), 0);
        rig.end();
    }

    #[cfg(windows)]
    #[test]
    fn a_watch_thread_that_wakes_the_loop_after_failing_already_reads_as_gone() {
        let mut poll = Poll::new().unwrap();
        let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
        let mut watcher = Watcher::new(waker).unwrap();
        // The thread is left to reach its wait.
        std::thread::sleep(Duration::from_millis(100));
        watcher.break_port();
        let mut events = Events::with_capacity(1);
        poll.poll(&mut events, Some(LONG)).unwrap();
        assert!(!events.is_empty(), "the loop is not woken");
        assert!(watcher.is_gone(), "a woken loop takes the ended watcher for a live one");
    }

    #[test]
    fn a_watch_put_in_place_after_its_caller_left_says_that_any_file_may_have_changed() {
        let mut rig = Rig::new("late");
        let folder = rig.folder("late");
        // No time to wait for the watch.
        rig.watcher.add_by(1, &folder, Instant::now()).unwrap();
        let found = rig.collect(&[(1, Some(""))]);
        assert!(named(&found, 1, ""), "{found:?}");
        rig.end();
    }

    #[test]
    fn a_folder_that_does_not_answer_keeps_one_thread_however_often_it_is_held() {
        let mut rig = Rig::new("one-thread");
        let (dead, held) = (rig.root.join(UNANSWERING), rig.folder("held"));
        for index in 0..2 * FOLDERS_ASKED {
            rig.watcher.add_by(index, &dead, Instant::now() + Duration::from_millis(5)).unwrap();
            rig.watcher.remove(index);
        }
        // Each thread that asks a folder holds a share of the list.
        assert_eq!(Arc::strong_count(&rig.watcher.asking.0), 2, "more than one thread for the folder");
        rig.watcher.add_by(100, &held, Instant::now() + LONG).unwrap();
        let waiting: Vec<usize> = lock(&rig.watcher.asking.0).values().map(Vec::len).collect();
        assert_eq!(waiting, [1], "the watches that were removed are kept");
        rig.end();
    }

    #[test]
    fn a_folder_that_does_not_answer_holds_up_no_other_and_only_so_many_threads() {
        let mut rig = Rig::new("bound");
        let (dead, held) = (|n: usize| rig.root.join(format!("{UNANSWERING}-{n}")), rig.folder("held"));
        let dead: Vec<PathBuf> = (0..FOLDERS_ASKED).map(dead).collect();
        let soon = || Instant::now() + Duration::from_millis(20);
        let later = || Instant::now() + LONG;
        rig.watcher.add_by(0, &dead[0], soon()).unwrap();
        rig.watcher.add_by(100, &held, later()).unwrap();
        write(&held, "after.json");
        let found = rig.collect(&[(100, Some("after.json"))]);
        assert!(named(&found, 100, "after.json"), "the folder that answers is not watched: {found:?}");
        for (index, folder) in dead.iter().enumerate().skip(1) {
            rig.watcher.add_by(index, folder, soon()).unwrap();
        }
        assert!(rig.watcher.add_by(FOLDERS_ASKED, &held, later()).is_err(), "more threads than the bound");
        assert_eq!(Arc::strong_count(&rig.watcher.asking.0), FOLDERS_ASKED + 1);
        assert_eq!(lock(&rig.watcher.asking.0).len(), FOLDERS_ASKED);
        assert_eq!(rig.watcher.asked(), FOLDERS_ASKED + 1, "the refused watch is kept");
        rig.end();
    }

    /// Waits for a call that hangs to wake the loop and for the watcher to be
    /// given up, releases `stuck`, and checks that `other` is watched again.
    #[cfg(target_os = "linux")]
    fn given_up_and_watched_again(poll: &mut Poll, folders: &mut Folders, stuck: &Path, other: &Path) {
        let mut events = Events::with_capacity(8);
        // News of a folder wakes the loop, and so does the look at the folder that follows it.
        loop {
            poll.poll(&mut events, Some(LONG)).unwrap();
            assert!(!events.is_empty(), "no wake after which the loop knows when to look again");
            if folders.next_retry().is_some() {
                break;
            }
        }
        let mut told = Vec::new();
        let end = Instant::now() + LONG;
        for wanted in [Told::Lost, Told::Watched] {
            while !told.contains(&wanted) && Instant::now() < end {
                std::thread::sleep(Duration::from_millis(50));
                folders.retry(Instant::now(), |path, news| {
                    if path == other {
                        told.push(news);
                    }
                });
            }
            folders.release(stuck);
        }
        assert_eq!(told, [Told::Lost, Told::Watched]);
        write(other, "after.json");
        let mut changed = false;
        while !changed && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(10));
            folders.take_changes(|_, news| changed |= news == Told::Changed("after.json".to_string()));
        }
        assert!(changed, "the other folder is not watched");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_removal_that_does_not_return_gives_the_watcher_up_and_the_other_folders_are_watched_again() {
        let rig = Rig::new("stuck-removal");
        let (stuck, other) = (rig.folder(portable::NEVER_UNWATCHED), rig.folder("other"));
        let mut poll = Poll::new().unwrap();
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap())).waiting_up_to(LONG);
        folders.hold(&stuck);
        folders.hold(&other);
        poll.poll(&mut Events::with_capacity(8), Some(Duration::ZERO)).unwrap();
        folders.release(&stuck);
        given_up_and_watched_again(&mut poll, &mut folders, &stuck, &other);
        rig.end();
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_watch_that_does_not_return_gives_the_watcher_up_and_the_other_folders_are_watched_again() {
        let rig = Rig::new("stuck-watch");
        let (stuck, other) = (rig.folder(portable::NEVER_WATCHED), rig.folder("other"));
        let mut poll = Poll::new().unwrap();
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap())).waiting_up_to(LONG);
        folders.hold(&other);
        poll.poll(&mut Events::with_capacity(8), Some(Duration::ZERO)).unwrap();
        // The loop's own wait, as this watch is never in place.
        let mut folders = folders.waiting_up_to(ADD_WAIT);
        folders.hold(&stuck);
        given_up_and_watched_again(&mut poll, &mut folders, &stuck, &other);
        rig.end();
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_folder_whose_look_does_not_return_holds_up_no_news_of_another() {
        let mut rig = Rig::new("look");
        let (dead, other) = (rig.folder(portable::UNLOOKABLE), rig.folder("other"));
        rig.add(1, &dead).unwrap();
        rig.add(2, &other).unwrap();
        // A change of the folder itself, which is looked at.
        fs::set_permissions(&dead, fs::metadata(&dead).unwrap().permissions()).unwrap();
        write(&dead, "held.json");
        write(&other, "after.json");
        let found = rig.collect(&[(2, Some("after.json"))]);
        assert!(named(&found, 2, "after.json"), "the other folder's change does not come through: {found:?}");
        assert!(found.iter().all(|(index, _)| *index != 1), "news of a folder passes its look: {found:?}");
        assert!(rig.watcher.gives_up_at().is_some(), "the look that hangs is not timed");
        rig.end();
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_look_that_does_not_return_gives_the_watcher_up_and_the_other_folders_are_watched_again() {
        let rig = Rig::new("stuck-look");
        let (stuck, other) = (rig.folder(portable::UNLOOKABLE), rig.folder("other"));
        let mut poll = Poll::new().unwrap();
        let mut folders = Folders::new(Arc::new(Waker::new(poll.registry(), Token(0)).unwrap())).waiting_up_to(LONG);
        folders.hold(&stuck);
        folders.hold(&other);
        poll.poll(&mut Events::with_capacity(8), Some(Duration::ZERO)).unwrap();
        fs::set_permissions(&stuck, fs::metadata(&stuck).unwrap().permissions()).unwrap();
        given_up_and_watched_again(&mut poll, &mut folders, &stuck, &other);
        rig.end();
    }

    #[test]
    fn a_removed_folder_is_reported_lost_once() {
        let mut rig = Rig::new("lost");
        let folder = rig.folder("goes");
        rig.add(3, &folder).unwrap();
        fs::remove_dir(&folder).unwrap();
        let found = rig.collect(&[(3, None)]);
        assert_eq!(found.iter().filter(|(index, change)| *index == 3 && change.is_none()).count(), 1, "{found:?}");
        rig.end();
    }

    #[test]
    fn a_removed_watch_reports_nothing_and_its_index_can_be_watched_again() {
        let mut rig = Rig::new("again");
        let (old, new) = (rig.folder("old"), rig.folder("new"));
        rig.add(4, &old).unwrap();
        rig.watcher.remove(4);
        rig.add(4, &new).unwrap();
        write(&old, "stale.json");
        write(&new, "fresh.json");
        let found = rig.collect(&[(4, Some("fresh.json"))]);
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
