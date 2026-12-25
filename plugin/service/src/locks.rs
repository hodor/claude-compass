//! The turn of a file that several processes write, held as a `.lock` beside
//! it, and the writing of a file whole. They are the rules of `_turn`,
//! `_write_whole` and `_write_new` in `reviewlib.py`, by which the command line
//! and the service wait for each other.

use std::ffi::OsString;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::mem;
use std::ops::Deref;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant, SystemTime};

use crate::{fault, proof};

/// How old the lock of a dead writer is, and how long a turn is waited for.
pub const LOCK_TIME: Duration = Duration::from_secs(30);
/// How long a wait for another program rests between two looks.
pub const REST: Duration = Duration::from_millis(20);
/// The most times a file is read or replaced while another program holds it.
pub const TRIES: usize = 50;

/// The locks of dead writers that a thread is taking away.
static CLEARING: Mutex<Vec<PathBuf>> = Mutex::new(Vec::new());

/// Why nothing was read or written.
pub struct Fault(Box<Refusal>);

/// The words of a refusal and its status.
pub struct Refusal {
    pub status: u16,
    pub words: String,
    /// Whether the file to make was there already.
    pub is_taken: bool,
}

impl Deref for Fault {
    type Target = Refusal;

    fn deref(&self) -> &Refusal {
        &self.0
    }
}

impl Fault {
    #[cold]
    #[inline(never)]
    fn new(status: u16, words: String, is_taken: bool) -> Self {
        Self(Box::new(Refusal { status, words, is_taken }))
    }

    /// What was sent, or a file, does not allow the write.
    #[cold]
    pub fn refused(words: String) -> Self {
        Self::new(409, words, false)
    }

    /// Another writer kept its turn to write `path`.
    #[cold]
    pub fn late(path: &Path) -> Self {
        Self::new(503, format!("{} is being written by another process", name_of(path)), false)
    }
}

/// `error` with the name of the file `path` that it is about.
#[cold]
#[inline(never)]
pub fn name_error(error: &io::Error, path: &Path) -> String {
    format!("{error}: {}", name_of(path))
}

/// The refusal of a write to `path`, a file of a review, that `error` stopped.
#[cold]
fn cannot_write(error: &io::Error, path: &Path) -> Fault {
    let words = format!("the review files could not be written ({})", name_error(error, path));
    Fault::new(503, words, error.kind() == io::ErrorKind::AlreadyExists)
}

impl From<io::Error> for Fault {
    #[cold]
    #[inline(never)]
    fn from(error: io::Error) -> Self {
        let words = format!("the review files could not be written ({error})");
        Self::new(503, words, error.kind() == io::ErrorKind::AlreadyExists)
    }
}

/// The refusal of a request with `status` and `words`.
#[cold]
#[inline(never)]
pub fn refusal(status: u16, words: &str) -> Fault {
    Fault::new(status, words.to_string(), false)
}

/// Whether another program keeps the file from being opened, moved or removed.
pub fn is_held(error: &io::Error) -> bool {
    // 32 is the sharing violation of Windows, 33 that of a locked part.
    error.kind() == io::ErrorKind::PermissionDenied || (cfg!(windows) && matches!(error.raw_os_error(), Some(32 | 33)))
}

/// Runs `action` again while another program holds its file, `TRIES` times at
/// most.
pub fn persist(action: &mut dyn FnMut() -> io::Result<()>) -> io::Result<()> {
    let mut left = TRIES;
    loop {
        fault::tick();
        left -= 1;
        match action() {
            Err(error) if left > 0 && is_held(&error) => fault::rest(REST),
            done => {
                fault::pause();
                return done;
            }
        }
    }
}

/// The name of `path` as a refusal says it.
pub fn name_of(path: &Path) -> String {
    path.file_name().unwrap_or_default().to_string_lossy().into_owned()
}

/// `path` with `end` after its name.
fn with_end(path: &Path, end: &str) -> PathBuf {
    let mut name = OsString::from(path);
    name.push(end);
    name.into()
}

/// The end of the name of a file that this writer alone makes, `.<process>.<8
/// hex digits>` and `end`.
pub fn unique_end(end: &str) -> io::Result<String> {
    Ok(format!(".{}.{}{end}", std::process::id(), proof::hex(&proof::random::<4>()?)))
}

/// The turn to write a file, given back when it is dropped.
pub struct Turn {
    lock: PathBuf,
    /// The time of the lock. One that is later by half of `LOCK_TIME` or more is of
    /// a writer that took the turn over.
    made: Option<SystemTime>,
}

/// Waits for the turn to write `path`: its `<name>.lock` is made once no other
/// writer has one. A lock older than `LOCK_TIME` is a dead writer's and is taken
/// over.
pub fn take_turn(path: &Path) -> Result<Turn, Fault> {
    let lock = with_end(path, ".lock");
    let until = Instant::now() + LOCK_TIME;
    loop {
        fault::check_wanted()?;
        fault::tick();
        match OpenOptions::new().write(true).create_new(true).open(&lock) {
            Ok(_) => {
                let made = time_of(&lock);
                return Ok(Turn { lock, made });
            }
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists || is_held(&error) => {}
            Err(error) => return Err(error.into()),
        }
        if is_dead(&lock) && clear(&lock) {
            continue;
        }
        if Instant::now() > until {
            return Err(Fault::late(path));
        }
        fault::rest(REST);
    }
}

/// The time of the file `path`, None when it cannot be told.
fn time_of(path: &Path) -> Option<SystemTime> {
    fault::tick();
    fs::metadata(path).and_then(|held| held.modified()).ok()
}

/// Whether `lock` is there and older than a living writer's can be.
fn is_dead(lock: &Path) -> bool {
    time_of(lock).and_then(|made| made.elapsed().ok()).is_some_and(|age| age > LOCK_TIME)
}

/// Removes the lock of a dead writer. One thread at a time looks at it again and
/// removes it, so none removes the lock that another has just made in its place.
fn clear(lock: &Path) -> bool {
    let clearing = || CLEARING.lock().unwrap_or_else(PoisonError::into_inner);
    {
        let mut held = clearing();
        if held.iter().any(|other| other == lock) {
            return false;
        }
        held.push(lock.to_path_buf());
    }
    let is_gone = is_dead(lock) && fs::remove_file(lock).is_ok();
    clearing().retain(|other| other != lock);
    is_gone
}

impl Drop for Turn {
    fn drop(&mut self) {
        let later = self.made.and_then(|made| time_of(&self.lock)?.duration_since(made).ok());
        // A file system that rounds times moves them by a few seconds at most.
        if later.is_none_or(|later| later < LOCK_TIME / 2) {
            let _ = persist(&mut || fs::remove_file(&self.lock));
        }
    }
}

/// A file that a writer makes beside the one it is for, removed when it is
/// dropped.
pub struct Draft(pub PathBuf);

impl Draft {
    /// The file `path`, which is not there yet, holding `bytes`. With `is_synced`
    /// the disk has them.
    pub fn write(path: PathBuf, bytes: &[u8], is_synced: bool) -> io::Result<Self> {
        fault::claim()?;
        fault::tick();
        let mut file = OpenOptions::new().write(true).create_new(true).open(&path)?;
        let draft = Self(path);
        write_bytes(&draft.0, &mut file, bytes)?;
        if is_synced {
            fault::tick();
            file.sync_all()?;
        }
        Ok(draft)
    }

    /// Leaves the file where it is; its path.
    pub fn keep(mut self) -> PathBuf {
        let path = mem::take(&mut self.0);
        mem::forget(self);
        path
    }
}

impl Drop for Draft {
    fn drop(&mut self) {
        // One that was moved to its place is not there.
        let _ = persist(&mut || fs::remove_file(&self.0));
    }
}

/// Writes `bytes` to `file`, opened from `path`.
pub fn write_bytes(path: &Path, file: &mut File, bytes: &[u8]) -> io::Result<()> {
    fault::inject::at_write(path, file, bytes)?;
    file.write_all(bytes)
}

fn write_draft(path: &Path, text: &str) -> io::Result<Draft> {
    Draft::write(with_end(path, &unique_end(".tmp")?), text.as_bytes(), false)
}

/// Replaces the file `path` by one that holds `text`: a reader meets the old file
/// or the new one.
pub fn write_whole(path: &Path, text: &str) -> Result<(), Fault> {
    let draft = write_draft(path, text).map_err(|error| cannot_write(&error, path))?;
    persist(&mut || fs::rename(&draft.0, path)).map_err(|error| match is_held(&error) {
        true => Fault::refused(format!("{} is held open by another process", name_of(path))),
        false => cannot_write(&error, path),
    })
}

/// Makes the file `path`, whole from its first moment. A fault that `is_taken`
/// when it is there, and it is left as it is.
pub fn write_new(path: &Path, text: &str) -> Result<(), Fault> {
    let draft = write_draft(path, text).map_err(|error| cannot_write(&error, path))?;
    fault::tick();
    fs::hard_link(&draft.0, path).map_err(|error| cannot_write(&error, path))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_folder(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("crs-locks-{name}-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        folder
    }

    fn set_age(path: &Path, seconds: u64) {
        let file = OpenOptions::new().write(true).open(path).unwrap();
        file.set_modified(SystemTime::now() - Duration::from_secs(seconds)).unwrap();
    }

    #[test]
    fn writers_that_find_one_dead_lock_hold_the_turn_one_at_a_time() {
        let folder = make_folder("dead");
        let path = folder.join("a.json");
        fs::write(with_end(&path, ".lock"), "").unwrap();
        set_age(&with_end(&path, ".lock"), 31);
        let holders = std::sync::atomic::AtomicUsize::new(0);
        std::thread::scope(|scope| {
            for _ in 0..8 {
                scope.spawn(|| {
                    let turn = take_turn(&path);
                    assert!(turn.is_ok());
                    let count = holders.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                    assert_eq!(count, 0, "two hold the turn");
                    std::thread::sleep(Duration::from_millis(5));
                    holders.fetch_sub(1, std::sync::atomic::Ordering::SeqCst);
                });
            }
        });
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 0, "a lock is left");
        fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_turn_that_was_taken_over_is_left_to_its_new_holder() {
        let folder = make_folder("over");
        let path = folder.join("a.json");
        let mut slow = take_turn(&path).ok().unwrap();
        set_age(&with_end(&path, ".lock"), 31);
        slow.made = time_of(&slow.lock);
        let next = take_turn(&path);
        drop(slow);
        assert!(with_end(&path, ".lock").exists());
        drop(next);
        assert!(!with_end(&path, ".lock").exists());
        fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_new_file_never_takes_the_place_of_one_that_is_there() {
        let folder = make_folder("new");
        let path = folder.join("a.json");
        assert!(write_new(&path, "one").is_ok());
        assert!(write_new(&path, "two").is_err_and(|fault| fault.is_taken));
        assert_eq!(fs::read_to_string(&path).unwrap(), "one");
        assert!(write_whole(&path, "three").is_ok());
        assert_eq!(fs::read_to_string(&path).unwrap(), "three");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1, "a draft is left");
        fs::remove_dir_all(&folder).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_file_that_cannot_be_replaced_is_left_whole_with_no_draft() {
        let folder = make_folder("kept");
        let path = folder.join("a.json");
        fs::write(&path, "old").unwrap();
        let reader = {
            use std::os::windows::fs::OpenOptionsExt;
            // Shared for reading alone, as an editor holds a file.
            OpenOptions::new().read(true).share_mode(1).open(&path).unwrap()
        };
        assert_eq!(write_whole(&path, "new").err().map(|fault| fault.status), Some(409));
        drop(reader);
        assert_eq!(fs::read_to_string(&path).unwrap(), "old");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 1, "a draft is left");
        fs::remove_dir_all(&folder).unwrap();
    }
}
