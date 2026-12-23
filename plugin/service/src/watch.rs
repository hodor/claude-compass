//! Folder watches that report changed file names to the server loop, waking it
//! through a `mio::Waker`. No thread here wakes unless the system has news.

/// What a watch reports about its folder.
pub enum Change {
    /// A file changed; an empty name says the system dropped records and any
    /// file may have changed.
    File(String),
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
    use std::thread;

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
    }

    struct Watch {
        index: usize,
        handle: HANDLE,
        closing: bool,
        overlapped: OVERLAPPED,
        buffer: [u32; BUFFER_WORDS],
    }

    pub struct Watcher {
        port: usize,
        commands: Sender<Command>,
        changes: Receiver<(usize, Change)>,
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
            thread::Builder::new()
                .name("watch".into())
                .stack_size(128 * 1024)
                .spawn(move || serve(port as HANDLE, command_queue, change_queue, waker))?;
            Ok(Self { port, commands, changes })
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
                size_of_val(&watch.buffer) as u32,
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
            buffer: [0; BUFFER_WORDS],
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
        loop {
            let (mut length, mut key, mut overlapped) = (0u32, 0usize, null_mut());
            let ok = unsafe { GetQueuedCompletionStatus(port, &mut length, &mut key, &mut overlapped, u32::MAX) };
            if ok == 0 && overlapped.is_null() {
                eprintln!("compass-review-service: watch: {}", io::Error::last_os_error());
                for watch in watches.values().filter(|w| !w.closing) {
                    let _ = changes.send((watch.index, Change::Lost));
                }
                let _ = waker.wake();
                // A pending read may still write into its buffer.
                std::mem::forget(watches);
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
    }
}
