//! `selftest follow` and `selftest watch`: the folder watch the server holds
//! folders with, run from the command line.
//!
//! `follow <folder>...` holds each folder, numbered from 0 in argument order,
//! and writes one line per event: `ready` once each folder that exists is
//! watched, then `changed <n> <name>`, `lost <n>` and `watched <n>`. The stdin
//! line `release <n>` gives up a hold and is answered with `released <n>`. It
//! ends with stdin.
//!
//! `watch <folder>` runs one case per behaviour of the watch in a folder it
//! makes inside `<folder>` and removes again, and writes `ok <case>` or
//! `FAIL <case>: <why>`.

use std::ffi::OsString;
use std::fs;
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{TryRecvError, channel};
use std::thread;
use std::time::{Duration, Instant};

use mio::{Events, Poll, Token, Waker};

use crate::fault;
use crate::watch::{Folders, Told};

/// The longest a hold waits for its watch to be in place.
const START: Duration = Duration::from_secs(5);
/// The longest a change takes to be reported.
const SEEN: Duration = Duration::from_millis(200);
/// The longest a loss takes to be told, and a folder made again to be watched.
const AGAIN: Duration = Duration::from_secs(2);
/// How long the news of a case's preparation is let pass, and how long silence
/// is listened to.
const QUIET: Duration = Duration::from_millis(300);

/// Held folders and the poll their watches wake.
struct Watching {
    poll: Poll,
    events: Events,
    waker: Arc<Waker>,
    folders: Folders,
}

impl Watching {
    fn new() -> io::Result<Self> {
        let poll = Poll::new()?;
        let waker = Arc::new(Waker::new(poll.registry(), Token(0))?);
        let folders = Folders::new(Arc::clone(&waker)).waiting_up_to(START);
        Ok(Self { poll, events: Events::with_capacity(8), waker, folders })
    }

    /// Waits for a wake, at most until `deadline`, and tells the news.
    fn turn(&mut self, deadline: Option<Instant>, mut tell: impl FnMut(&Path, Told)) -> io::Result<()> {
        let due = deadline.into_iter().chain(self.folders.next_retry()).min();
        let timeout = due.map(|at| at.saturating_duration_since(Instant::now()));
        if let Err(error) = self.poll.poll(&mut self.events, timeout)
            && error.kind() != io::ErrorKind::Interrupted
        {
            return Err(error);
        }
        self.folders.take_changes(&mut tell);
        self.folders.retry(Instant::now(), &mut tell);
        Ok(())
    }
}

fn say(line: &str) -> io::Result<()> {
    let mut out = io::stdout().lock();
    writeln!(out, "{line}")?;
    out.flush()
}

pub fn follow(folders: &[OsString]) -> io::Result<()> {
    let mut watching = Watching::new()?;
    // The folder of each number, until it is released.
    let mut held: Vec<Option<PathBuf>> = folders.iter().map(|folder| Some(PathBuf::from(folder))).collect();
    for folder in held.iter().flatten() {
        watching.folders.hold(folder);
    }
    let (queue, lines) = channel();
    let waker = Arc::clone(&watching.waker);
    fault::spawn(
        "stdin",
        fault::WIDE_STACK,
        Box::new(move || {
            for line in io::stdin().lock().lines().map_while(Result::ok) {
                if queue.send(line).is_err() || waker.wake().is_err() {
                    return;
                }
            }
            // The loop wakes to find the queue closed.
            drop(queue);
            let _ = waker.wake();
        }),
    )?;
    say("ready")?;
    loop {
        let mut news = Vec::new();
        watching.turn(None, |folder, told| news.push((folder.to_path_buf(), told)))?;
        for (folder, told) in news {
            let numbers = held.iter().enumerate().filter(|(_, held)| held.as_ref() == Some(&folder));
            for (number, _) in numbers {
                say(&match &told {
                    Told::Changed(name) => format!("changed {number} {name}"),
                    Told::Lost => format!("lost {number}"),
                    Told::Watched => format!("watched {number}"),
                })?;
            }
        }
        loop {
            let line = match lines.try_recv() {
                Ok(line) => line,
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => return Ok(()),
            };
            let number: Option<usize> = line.strip_prefix("release ").and_then(|number| number.parse().ok());
            let folder = number.and_then(|number| held.get_mut(number)).and_then(Option::take);
            let (Some(number), Some(folder)) = (number, folder) else {
                return Err(io::Error::new(io::ErrorKind::InvalidInput, format!("nothing to do for `{line}`")));
            };
            watching.folders.release(&folder);
            say(&format!("released {number}"))?;
        }
    }
}

/// One case's held folders and what was told of them since its last action.
struct Case {
    watching: Watching,
    told: Vec<(PathBuf, Told)>,
}

impl Case {
    fn hold(folders: &[&Path]) -> Result<Self, String> {
        let watching = Watching::new().map_err(|error| format!("no watch: {error}"))?;
        let mut case = Self { watching, told: Vec::new() };
        for folder in folders {
            case.watching.folders.hold(folder);
        }
        case.listen(QUIET)?;
        Ok(case)
    }

    fn turn(&mut self, deadline: Instant) -> Result<(), String> {
        let told = &mut self.told;
        let turned = self.watching.turn(Some(deadline), |folder, news| told.push((folder.to_path_buf(), news)));
        turned.map_err(|error| format!("the wait failed: {error}"))
    }

    fn listen(&mut self, time: Duration) -> Result<(), String> {
        let end = Instant::now() + time;
        while Instant::now() < end {
            self.turn(end)?;
        }
        Ok(())
    }

    fn has_told(&self, folder: &Path, news: &Told) -> bool {
        self.told.iter().any(|(held, told)| held == folder && told == news)
    }

    /// Does `action` and waits up to `within` for each of `wanted`.
    fn expect(
        &mut self,
        within: Duration,
        action: impl FnOnce() -> io::Result<()>,
        wanted: &[(&Path, Told)],
    ) -> Result<(), String> {
        self.told.clear();
        let end = Instant::now() + within;
        action().map_err(|error| format!("the change failed: {error}"))?;
        while !wanted.iter().all(|(folder, news)| self.has_told(folder, news)) {
            if Instant::now() >= end {
                return Err(format!("no {wanted:?} within {within:?}; told {:?}", self.told));
            }
            self.turn(end)?;
        }
        Ok(())
    }
}

fn changed(name: &str) -> Told {
    Told::Changed(name.to_string())
}

fn make(folder: &Path) -> Result<(), String> {
    fs::create_dir_all(folder).map_err(|error| format!("{}: {error}", folder.display()))
}

fn write(path: &Path) -> Result<(), String> {
    fs::write(path, "x").map_err(|error| format!("{}: {error}", path.display()))
}

fn case_made(root: &Path) -> Result<(), String> {
    let mut case = Case::hold(&[root])?;
    case.expect(SEEN, || fs::File::create(root.join("made.json")).map(drop), &[(root, changed("made.json"))])
}

fn case_written(root: &Path) -> Result<(), String> {
    let file = root.join("held.json");
    write(&file)?;
    let mut case = Case::hold(&[root])?;
    let append = || fs::OpenOptions::new().append(true).open(&file)?.write_all(b"more");
    case.expect(SEEN, append, &[(root, changed("held.json"))])
}

fn case_renamed(root: &Path) -> Result<(), String> {
    let (old, new) = (root.join("old name.json"), root.join("new name.json"));
    write(&old)?;
    let mut case = Case::hold(&[root])?;
    let wanted = [(root, changed("old name.json")), (root, changed("new name.json"))];
    case.expect(SEEN, || fs::rename(&old, &new), &wanted)
}

fn case_removed(root: &Path) -> Result<(), String> {
    let file = root.join("gone.json");
    write(&file)?;
    let mut case = Case::hold(&[root])?;
    case.expect(SEEN, || fs::remove_file(&file), &[(root, changed("gone.json"))])
}

/// A link to the folder `target`: a symbolic link, or on Windows without the
/// right to make one, a junction.
fn link(target: &Path, link: &Path) -> io::Result<()> {
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(target, link)
    }
    #[cfg(windows)]
    {
        std::os::windows::fs::symlink_dir(target, link).or_else(|_| junction(target, link))
    }
}

/// Makes `link` a junction to the folder `target`, an absolute path on a local
/// drive. Making a junction needs no right.
#[cfg(windows)]
fn junction(target: &Path, link: &Path) -> io::Result<()> {
    use std::os::windows::ffi::OsStrExt;
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;

    use windows_sys::Win32::Storage::FileSystem::{FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT};
    use windows_sys::Win32::System::IO::DeviceIoControl;
    use windows_sys::Win32::System::Ioctl::FSCTL_SET_REPARSE_POINT;
    use windows_sys::Win32::System::SystemServices::IO_REPARSE_TAG_MOUNT_POINT;

    // The mount point form of `REPARSE_DATA_BUFFER`: the tag, the length of
    // what follows the first eight bytes, a reserved zero, the offset and length
    // of the substitute name and of the print name, then the two names, each
    // ended by a zero.
    let print: Vec<u16> = target.as_os_str().encode_wide().collect();
    let substitute: Vec<u16> = r"\??\".encode_utf16().chain(print.iter().copied()).collect();
    let (substitute_bytes, print_bytes) = ((substitute.len() * 2) as u16, (print.len() * 2) as u16);
    let length = 8 + substitute_bytes + 2 + print_bytes + 2;
    let fields = [length, 0, 0, substitute_bytes, substitute_bytes + 2, print_bytes];
    let names = substitute.iter().chain([&0]).chain(&print).chain([&0]);
    let mut data = IO_REPARSE_TAG_MOUNT_POINT.to_le_bytes().to_vec();
    data.extend(fields.iter().chain(names).flat_map(|unit| unit.to_le_bytes()));

    fs::create_dir(link)?;
    let folder = fs::OpenOptions::new()
        .write(true)
        .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
        .open(link)?;
    let mut returned = 0;
    // SAFETY: the handle is open for the call, which reads `data` and writes
    // only `returned`.
    let set = unsafe {
        DeviceIoControl(
            folder.as_raw_handle(),
            FSCTL_SET_REPARSE_POINT,
            data.as_ptr().cast(),
            data.len() as u32,
            std::ptr::null_mut(),
            0,
            &mut returned,
            std::ptr::null_mut(),
        )
    };
    if set == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
}

fn case_link(root: &Path) -> Result<(), String> {
    let (real, via) = (root.join("real"), root.join("via"));
    make(&real)?;
    link(&real, &via).map_err(|error| format!("no link: {error}"))?;
    let mut case = Case::hold(&[&via])?;
    let behind = || fs::write(real.join("behind.json"), "x");
    case.expect(SEEN, behind, &[(&via, changed("behind.json"))])
}

fn case_page_folder(root: &Path) -> Result<(), String> {
    let review = root.join("reviews");
    let pages = review.join("pages");
    make(&pages)?;
    let mut case = Case::hold(&[&review, &pages])?;
    let inside = || fs::write(pages.join("inside.html"), "x");
    case.expect(SEEN, inside, &[(&pages, changed("inside.html"))])?;
    if case.has_told(&review, &changed("inside.html")) {
        return Err("a file of the page folder was told as one of the review folder".to_string());
    }
    let beside = || fs::write(review.join("beside.json"), "x");
    case.expect(SEEN, beside, &[(&review, changed("beside.json"))])
}

fn case_lost(root: &Path) -> Result<(), String> {
    let folder = root.join("reviews");
    make(&folder)?;
    let mut case = Case::hold(&[&folder])?;
    case.expect(AGAIN, || fs::remove_dir(&folder), &[(&folder, Told::Lost)])
}

/// Makes `folder`, trying while the removed one is still held by the system.
fn make_again(folder: &Path) -> io::Result<()> {
    let end = Instant::now() + AGAIN;
    loop {
        match fs::create_dir(folder) {
            Err(error) if Instant::now() > end => return Err(error),
            Err(_) => thread::sleep(Duration::from_millis(5)),
            Ok(()) => return Ok(()),
        }
    }
}

fn case_watched_again(root: &Path) -> Result<(), String> {
    let folder = root.join("reviews");
    make(&folder)?;
    let mut case = Case::hold(&[&folder])?;
    case.expect(AGAIN, || fs::remove_dir(&folder), &[(&folder, Told::Lost)])?;
    case.expect(AGAIN, || make_again(&folder), &[(&folder, Told::Watched)])?;
    let new = || fs::write(folder.join("new.json"), "x");
    case.expect(SEEN, new, &[(&folder, changed("new.json"))])
}

fn case_released(root: &Path) -> Result<(), String> {
    let (first, second) = (root.join("first"), root.join("second"));
    make(&first)?;
    make(&second)?;
    let mut case = Case::hold(&[&first, &second])?;
    let before = || fs::write(first.join("before.json"), "x");
    case.expect(SEEN, before, &[(&first, changed("before.json"))])?;
    case.watching.folders.release(&first);
    let after = || {
        fs::write(first.join("after.json"), "x")?;
        fs::write(second.join("other.json"), "x")
    };
    case.expect(SEEN, after, &[(&second, changed("other.json"))])?;
    case.listen(QUIET)?;
    if case.has_told(&first, &changed("after.json")) {
        return Err("a released folder still reports".to_string());
    }
    Ok(())
}

/// Runs a case in the empty folder it is given.
type Run = fn(&Path) -> Result<(), String>;

const CASES: [(&str, Run); 9] = [
    ("made", case_made),
    ("written", case_written),
    ("renamed", case_renamed),
    ("removed", case_removed),
    ("link", case_link),
    ("page-folder", case_page_folder),
    ("lost", case_lost),
    ("watched-again", case_watched_again),
    ("released", case_released),
];

pub fn watch(folder: &Path) -> io::Result<()> {
    let named = |error: io::Error| io::Error::new(error.kind(), format!("{}: {error}", folder.display()));
    if !folder.is_dir() {
        return Err(named(io::Error::new(io::ErrorKind::NotADirectory, "not a folder")));
    }
    // A link's target is read from the link's own folder, so the paths are whole.
    let scratch = std::path::absolute(folder)?.join(format!("compass-selftest-{}", std::process::id()));
    fs::create_dir(&scratch).map_err(named)?;
    let mut failed = 0;
    let mut said = Ok(());
    for (name, run) in CASES {
        let root = scratch.join(name);
        let line = match make(&root).and_then(|()| run(&root)) {
            Ok(()) => format!("ok {name}"),
            Err(why) => {
                failed += 1;
                format!("FAIL {name}: {why}")
            }
        };
        said = said.and_then(|()| say(&line));
    }
    fs::remove_dir_all(&scratch).map_err(named)?;
    said?;
    if failed > 0 {
        return Err(named(io::Error::other(format!("{failed} watch cases failed"))));
    }
    Ok(())
}
