//! The files by which the service and Compass's Python command line find each
//! other, in the forms `reviewserve.py` and `reviewpost.py` read and write:
//! the machine record `review-service.json` and the port record
//! `review-ports.json` in the Compass home, and each project's `serve.json`.
//! Each file is replaced whole, and the port record only under the lock that
//! `hold_file_lock` takes on `review-ports.lock`.

use std::collections::{HashSet, VecDeque};
use std::fmt::Write as _;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, Write as _};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{RecvTimeoutError, channel};
use std::sync::{LazyLock, Mutex, PoisonError};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::fault::{self, Context};
use crate::pyvalue::{self, Value, to_os};
use crate::{Stamp, proof};

const MACHINE_RECORD: &str = "review-service.json";
const PORT_RECORD: &str = "review-ports.json";
const PORT_LOCK: &str = "review-ports.lock";
/// The longest a read or a replace waits while Windows refuses it because
/// another process has the file open.
const BUSY: Duration = Duration::from_secs(1);
/// The longest a write of the port record waits for the writes before it.
const LOCK_WAIT: Duration = Duration::from_secs(5);
/// The longest an attach waits for the look for gone projects.
const GONE_WAIT: Duration = Duration::from_millis(500);
/// The most threads that work the queue of looks no attach waits for.
const FAR_LOOKS: usize = 4;
/// The most times a queued project is looked at while the record is written
/// during the look.
const FAR_TRIES: usize = 3;
/// The fewest characters of a secret.
const SECRET_MIN: usize = 32;

fn is_held(error: &io::Error) -> bool {
    // 32 is the sharing violation of Windows.
    error.kind() == io::ErrorKind::PermissionDenied || (cfg!(windows) && error.raw_os_error() == Some(32))
}

/// The result of `action`, run again for `BUSY` while another process holds its
/// file.
fn retry_while_open<T>(mut action: impl FnMut() -> io::Result<T>) -> io::Result<T> {
    let deadline = Instant::now() + BUSY;
    loop {
        fault::tick();
        match action() {
            Err(error) if is_held(&error) && Instant::now() < deadline => thread::sleep(Duration::from_millis(10)),
            done => return done,
        }
    }
}

/// Writes `text` beside `path` and renames it over `path`, so a reader meets
/// the old file or the new one. A `private` file is for this user alone where
/// the system has file modes. `may_replace` is asked before each try, and a file
/// it refuses to replace is an error of the kind `ResourceBusy`.
fn replace_whole(path: &Path, text: &str, private: bool, may_replace: impl Fn() -> bool) -> io::Result<()> {
    let name = path.file_name().and_then(|name| name.to_str()).unwrap_or_default();
    let tail = proof::hex(&proof::random::<4>()?);
    let draft = path.with_file_name(format!("{name}.{}.{tail}.tmp", std::process::id()));
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    if private {
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    }
    #[cfg(not(unix))]
    let _ = private;
    fault::tick();
    let done = options.open(&draft).and_then(|mut file| file.write_all(text.as_bytes())).and_then(|()| {
        retry_while_open(|| match may_replace() {
            true => fs::rename(&draft, path),
            false => Err(io::Error::new(io::ErrorKind::ResourceBusy, "the file changed meanwhile")),
        })
    });
    if done.is_err() {
        let _ = fs::remove_file(&draft);
    }
    done
}

/// Writes the machine record of this process, which listens on `port`.
/// `handover` names, each as its vault and its port, the projects a successor is
/// to attach: those this service has yet to attach and, once it is `ending`,
/// those it serves.
pub fn write_machine_record(
    home: &Path,
    port: u16,
    secret: &str,
    stamp: &Stamp,
    handover: &[(String, u16)],
    ending: bool,
) -> io::Result<()> {
    /// The start of this process, in seconds since the epoch, taken at the first
    /// write, which comes before anything is served.
    static STARTED: LazyLock<f64> =
        LazyLock::new(|| SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64()));
    let started = *STARTED;
    let mut text = format!("{{\n  \"pid\": {},\n  \"port\": {port},\n  \"secret\": ", std::process::id());
    pyvalue::write_string(&mut text, secret);
    let _ = write!(text, ",\n  \"protocol\": {},\n  \"stamp\": {{\"commit\": ", crate::PROTOCOL);
    pyvalue::write_string(&mut text, stamp.commit);
    let edited = stamp.edited.map_or_else(|| "\"\"".to_string(), |at| at.to_string());
    let _ = write!(text, ", \"time\": {}, \"edited\": {edited}}},\n  \"started\": {started}", stamp.time);
    if ending {
        text.push_str(",\n  \"ending\": true");
    }
    if !handover.is_empty() {
        text.push_str(",\n  \"handover\": [");
        for (at, (vault, port)) in handover.iter().enumerate() {
            text.push_str(if at > 0 { ", [" } else { "[" });
            pyvalue::write_string(&mut text, vault);
            let _ = write!(text, ", {port}]");
        }
        text.push(']');
    }
    text.push_str("\n}");
    replace_whole(&home.join(MACHINE_RECORD), &text, true, || true)
}

fn read_machine(home: &Path) -> Option<Value> {
    read_text(&home.join(MACHINE_RECORD)).ok().flatten().and_then(|text| pyvalue::loads(&text))
}

/// Whether the machine record names a process other than this one.
pub fn names_another_process(home: &Path) -> bool {
    let own = std::process::id().to_string();
    let record = read_machine(home);
    matches!(record.as_ref().and_then(|record| record.get("pid")), Some(Value::Int(pid)) if **pid != *own)
}

/// The projects the machine record hands on, each as its vault and its port.
pub fn read_handover(home: &Path) -> Vec<(String, u16)> {
    let record = read_machine(home);
    let Some(Value::List(projects)) = record.as_ref().and_then(|record| record.get("handover")) else {
        return Vec::new();
    };
    projects
        .iter()
        .filter_map(|project| -> Option<(String, u16)> {
            let Value::List(fields) = project else {
                return None;
            };
            Some((fields.first()?.as_str()?.to_string(), fields.get(1).and_then(as_port)?))
        })
        .collect()
}

/// The text of `path` without its byte order mark, None when there is no file.
/// An error of kind `InvalidData` says it is not UTF-8.
pub fn read_text(path: &Path) -> io::Result<Option<String>> {
    match retry_while_open(|| fs::read_to_string(path)) {
        Ok(text) => Ok(Some(text.strip_prefix('\u{feff}').map(str::to_string).unwrap_or(text))),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// What the `serve.json` of a project names.
#[derive(Default)]
pub struct Info {
    pub port: Option<u16>,
    pub secret: Option<String>,
    pub pid: Option<u32>,
    /// Whether the command line takes the file: a port, a pid and a secret.
    pub whole: bool,
}

impl Info {
    /// Whether the command line takes the file and finds `port` and `secret` in
    /// it.
    pub fn names(&self, port: u16, secret: &str) -> bool {
        self.whole && self.port == Some(port) && self.secret.as_deref() == Some(secret)
    }
}

fn info_path(vault: &Path) -> PathBuf {
    vault.join("tmp").join("review").join("serve.json")
}

fn as_port(value: &Value) -> Option<u16> {
    match value {
        Value::Int(digits) => digits.parse().ok().filter(|port| *port > 0),
        _ => None,
    }
}

/// Reads the `serve.json` of the project at `vault`, empty when there is none
/// or it holds no JSON object. The error, of the kind `ResourceBusy`, says that
/// the file is there and could not be read, so what it names is not known.
pub fn read_info(vault: &Path) -> io::Result<Info> {
    let text = match read_text(&info_path(vault)) {
        Err(error) if !matches!(error.kind(), io::ErrorKind::InvalidData | io::ErrorKind::NotADirectory) => {
            return Err(io::Error::new(io::ErrorKind::ResourceBusy, format!("serve.json cannot be read: {error}")));
        }
        text => text.ok().flatten(),
    };
    let Some(body) = text.and_then(|text| pyvalue::loads(&text)) else {
        return Ok(Info::default());
    };
    let port = body.get("port").and_then(as_port);
    // A string holding `NUL` or a surrogate is held with `NUL`, and is no secret.
    let secret = body
        .get("secret")
        .and_then(Value::as_str)
        .filter(|secret| !secret.contains('\0') && secret.chars().count() >= SECRET_MIN)
        .map(str::to_string);
    let whole = port.is_some() && secret.is_some() && body.get("pid").is_some_and(Value::is_int);
    let pid: Option<u32> = match body.get("pid") {
        Some(Value::Int(digits)) => digits.parse().ok().filter(|pid| *pid > 0),
        _ => None,
    };
    Ok(Info { port, secret, pid, whole })
}

/// Writes the `serve.json` of the project at `vault`, which exists, naming this
/// process. A file that another process writes meanwhile is left.
pub fn write_info(vault: &Path, port: u16, secret: &str) -> io::Result<()> {
    let path = info_path(vault);
    fault::tick();
    let before = fs::read(&path).ok();
    if let Some(folder) = path.parent() {
        fault::tick();
        fs::create_dir_all(folder)?;
    }
    let mut text = format!("{{\n  \"port\": {port},\n  \"pid\": {},\n  \"secret\": ", std::process::id());
    pyvalue::write_string(&mut text, secret);
    text.push_str("\n}");
    replace_whole(&path, &text, false, || fs::read(&path).ok() == before)
}

/// The members of `text`, a whole JSON object, each with its key and the text
/// of its value.
fn split_members(text: &str) -> Vec<(String, &str)> {
    let bytes = text.as_bytes();
    let mut members = Vec::new();
    let (mut depth, mut quoted, mut at) = (0_usize, false, 0);
    // The start of the current key or value, and the key once its colon is met.
    let (mut from, mut key) = (0, None);
    while at < bytes.len() {
        match bytes[at] {
            b'\\' if quoted => at += 1,
            b'"' => quoted = !quoted,
            _ if quoted => {}
            b'{' | b'[' => {
                depth += 1;
                if depth == 1 {
                    from = at + 1;
                }
            }
            b':' if depth == 1 => {
                key = pyvalue::loads(&text[from..at]).and_then(|name| name.as_str().map(str::to_string));
                from = at + 1;
            }
            byte @ (b',' | b'}' | b']') => {
                if depth == 1
                    && let Some(key) = key.take()
                {
                    members.push((key, text[from..at].trim()));
                    from = at + 1;
                }
                if byte != b',' {
                    depth = depth.saturating_sub(1);
                }
            }
            _ => {}
        }
        at += 1;
    }
    members
}

/// The port record as `(vault folder, text of its value)`, each key once, empty
/// when there is none. An error of kind `InvalidData` says it holds no JSON
/// object.
fn read_ports(path: &Path) -> io::Result<Vec<(String, String)>> {
    let Some(text) = read_text(path)? else {
        return Ok(Vec::new());
    };
    if !matches!(pyvalue::loads(&text), Some(Value::Dict(_))) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let mut held: Vec<(String, String)> = Vec::new();
    for (key, value) in split_members(&text) {
        match held.iter_mut().find(|(known, _)| *known == key) {
            Some(entry) => entry.1 = value.to_string(),
            None => held.push((key, value.to_string())),
        }
    }
    Ok(held)
}

/// Whether `path` is on a disk fixed in this machine.
#[cfg(windows)]
fn is_fixed_disk(path: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    use std::path::Component;

    use windows_sys::Win32::Storage::FileSystem::GetDriveTypeW;

    /// What `GetDriveTypeW` answers for such a disk.
    const DRIVE_FIXED: u32 = 3;
    let Some(Component::Prefix(drive)) = path.components().next() else {
        return false;
    };
    let root: Vec<u16> = drive.as_os_str().encode_wide().chain([u16::from(b'\\'), 0]).collect();
    // SAFETY: `root` ends in NUL.
    unsafe { GetDriveTypeW(root.as_ptr()) == DRIVE_FIXED }
}

#[cfg(not(windows))]
fn is_fixed_disk(_: &Path) -> bool {
    true
}

/// Whether `path` is named as one on a fixed disk of this machine.
fn is_local(path: &Path) -> bool {
    let named = path.as_os_str().as_encoded_bytes();
    path.is_absolute() && !named.starts_with(br"\\") && !named.starts_with(b"//") && is_fixed_disk(path)
}

/// Whether a link lies on the way to `path`, so that a look at it may leave the
/// disk its name says. No link is followed to tell.
fn passes_a_link(path: &Path) -> bool {
    let way: Vec<&Path> = path.ancestors().collect();
    way.iter().rev().any(|part| fs::symlink_metadata(part).is_ok_and(|held| held.file_type().is_symlink()))
}

/// Whether the project of the vault folder `vault`, a held string, is deleted
/// or moved, by the rules of `is_known_gone` in `reviewserve.py`: the vault is
/// absent while the folder that held the project is there. Only a path named as
/// one on a fixed disk of this machine is tested; a link on it may lead away.
pub fn is_known_gone(vault: &str) -> bool {
    let path = PathBuf::from(to_os(vault));
    fault::inject::at_look(&path);
    is_local(&path)
        && fs::metadata(&path).is_err_and(|error| error.kind() == io::ErrorKind::NotFound)
        && path.parent().and_then(Path::parent).is_some_and(Path::is_dir)
}

/// Set while the look that attaches wait for runs.
static NEAR_LOOK: AtomicBool = AtomicBool::new(false);
/// The looks that no attach waits for.
static FAR: Mutex<FarLooks> = Mutex::new(FarLooks { waiting: VecDeque::new(), running: Vec::new() });

/// Recorded projects to look at, each once: those that wait for a thread, and
/// those a thread is at.
struct FarLooks {
    waiting: VecDeque<String>,
    running: Vec<String>,
}

/// Runs `work` on a thread that looks for gone projects; whether it started.
fn spawn_look(work: impl FnOnce() + Send + 'static) -> bool {
    thread::Builder::new().name("gone".into()).stack_size(128 * 1024).spawn(work).is_ok()
}

/// Queues a look at each of `vaults` that has none, and starts threads for the
/// queue, at most `FAR_LOOKS` of them.
fn look_later(home: &Path, vaults: Vec<String>) {
    let mut looks = FAR.lock().unwrap_or_else(PoisonError::into_inner);
    for vault in vaults {
        if !looks.waiting.contains(&vault) && !looks.running.contains(&vault) {
            looks.waiting.push_back(vault);
        }
    }
    while looks.running.len() < FAR_LOOKS {
        let Some(vault) = looks.waiting.pop_front() else {
            return;
        };
        looks.running.push(vault.clone());
        let (home, of) = (home.to_path_buf(), vault.clone());
        if !spawn_look(move || work_looks(&home, of)) {
            looks.running.retain(|held| *held != vault);
            return;
        }
    }
}

/// Looks at `vault`, then at what waits, until nothing does.
fn work_looks(home: &Path, mut vault: String) {
    loop {
        fault::guard(Context::Service, || drop_if_gone(home, &vault));
        let mut looks = FAR.lock().unwrap_or_else(PoisonError::into_inner);
        looks.running.retain(|held| *held != vault);
        let Some(next) = looks.waiting.pop_front() else {
            return;
        };
        looks.running.push(next.clone());
        vault = next;
    }
}

/// What changes when the file at `path` is replaced or written.
fn stamp_of(path: &Path) -> Option<(SystemTime, u64)> {
    let held = fs::metadata(path).ok()?;
    Some((held.modified().ok()?, held.len()))
}

/// Drops `vault` from the record of `home` when it is known to be gone. A record
/// written during the look may be of the project come back, so it is then looked
/// at again, `FAR_TRIES` times in all.
fn drop_if_gone(home: &Path, vault: &str) {
    let target = home.join(PORT_RECORD);
    let gone = HashSet::from([vault.to_string()]);
    for _ in 0..FAR_TRIES {
        let seen = stamp_of(&target);
        if !is_known_gone(vault) {
            return;
        }
        let done = lock_ports(home).and_then(|lock| {
            let unwritten = stamp_of(&target) == seen;
            let done = if unwritten { write_port(&target, None, &gone) } else { Ok(()) };
            let _ = lock.unlock();
            done.map(|()| unwritten)
        });
        match done {
            Ok(true) => return,
            Ok(false) => {}
            Err(error) => return fault::report(&format!("port record: {error}")),
        }
    }
}

/// Those of `vaults` that are known to be gone and whose paths hold no link,
/// looked at on a thread of its own that is waited for at most `GONE_WAIT`; a
/// project not told by then is not gone. A project behind a link is not waited
/// for: its look is queued, and drops it from the record of `home` if it is
/// gone. While the waited-for look runs, which a folder that does not answer can
/// make for long, no other starts and every project is queued that way.
fn find_gone(home: &Path, vaults: Vec<String>) -> HashSet<String> {
    if NEAR_LOOK.swap(true, Ordering::AcqRel) {
        look_later(home, vaults);
        return HashSet::new();
    }
    let (found, told) = channel();
    let home = home.to_path_buf();
    let started = spawn_look(move || {
        fault::guard(Context::Service, || {
            let (far, near): (Vec<String>, Vec<String>) = vaults
                .into_iter()
                .filter(|vault| is_local(Path::new(&to_os(vault))))
                .partition(|vault| passes_a_link(Path::new(&to_os(vault))));
            look_later(&home, far);
            for vault in near {
                if is_known_gone(&vault) && found.send(vault).is_err() {
                    break;
                }
            }
        });
        // Freed before the channel closes, so the wait ends with the next look
        // free to start.
        NEAR_LOOK.store(false, Ordering::Release);
        drop(found);
    });
    let mut gone = HashSet::new();
    if !started {
        NEAR_LOOK.store(false, Ordering::Release);
        return gone;
    }
    let deadline = Instant::now() + GONE_WAIT;
    loop {
        fault::tick();
        let left = deadline.saturating_duration_since(Instant::now());
        match told.recv_timeout(left.min(Duration::from_millis(50))) {
            Ok(vault) => {
                gone.insert(vault);
            }
            Err(RecvTimeoutError::Timeout) if !left.is_zero() => {}
            Err(_) => return gone,
        }
    }
}

/// `(vault folder, port)` of the projects the record keeps a port for, those a
/// look found gone left out. A record that cannot be read keeps none.
pub fn kept_ports(home: &Path) -> Vec<(String, u16)> {
    let held = read_ports(&home.join(PORT_RECORD)).unwrap_or_default();
    let mut kept: Vec<(String, u16)> =
        held.into_iter().filter_map(|(vault, value)| Some((vault, as_port(&pyvalue::loads(&value)?)?))).collect();
    let gone = find_gone(home, kept.iter().map(|(vault, _)| vault.clone()).collect());
    kept.retain(|(vault, _)| !gone.contains(vault));
    kept
}

/// The open lock file of the port record, locked until it is unlocked.
fn lock_ports(home: &Path) -> io::Result<File> {
    let file = OpenOptions::new().read(true).write(true).create(true).truncate(false).open(home.join(PORT_LOCK))?;
    let deadline = Instant::now() + LOCK_WAIT;
    loop {
        // Each try ticks, so a wait for another process's lock is not counted as a slow read.
        fault::tick();
        match file.try_lock() {
            Ok(()) => return Ok(file),
            Err(TryLockError::Error(error)) => return Err(error),
            Err(TryLockError::WouldBlock) if Instant::now() < deadline => thread::sleep(Duration::from_millis(50)),
            Err(TryLockError::WouldBlock) => return Err(io::ErrorKind::TimedOut.into()),
        }
    }
}

/// Records that the project of `vault` keeps `port`, and drops the projects its
/// look finds gone. Every other entry stays. A record that holds no JSON object
/// is kept beside the new one as `.unreadable`.
pub fn reserve_port(home: &Path, vault: &str, port: u16) -> io::Result<()> {
    let target = home.join(PORT_RECORD);
    // Gone projects are looked for before the lock is taken, so no other writer
    // waits for a disk that does not answer.
    let others = read_ports(&target).unwrap_or_default().into_iter().map(|(known, _)| known);
    let mut gone = find_gone(home, others.filter(|known| known != vault).collect());
    let lock = lock_ports(home)?;
    // A project that came back while the lock was waited for stays.
    gone.retain(|known| is_known_gone(known));
    let done = write_port(&target, Some((vault, port)), &gone);
    let _ = lock.unlock();
    done
}

fn write_port(target: &Path, mine: Option<(&str, u16)>, gone: &HashSet<String>) -> io::Result<()> {
    let mut held = match read_ports(target) {
        Err(error) if error.kind() == io::ErrorKind::InvalidData => {
            let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |since| since.as_nanos());
            let aside = target.with_file_name(format!("{PORT_RECORD}.{now}.unreadable"));
            retry_while_open(|| fs::rename(target, &aside))?;
            Vec::new()
        }
        read => read?,
    };
    let count = held.len();
    held.retain(|(known, _)| !gone.contains(known));
    if mine.is_none() && held.len() == count {
        return Ok(());
    }
    if let Some((vault, port)) = mine {
        match held.iter_mut().find(|(known, _)| known == vault) {
            Some(entry) => entry.1 = port.to_string(),
            None => held.push((vault.to_string(), port.to_string())),
        }
    }
    let mut text = String::from("{");
    for (at, (key, value)) in held.iter().enumerate() {
        text.push_str(if at > 0 { ",\n  " } else { "\n  " });
        pyvalue::write_string(&mut text, key);
        text.push_str(": ");
        text.push_str(value);
    }
    text.push_str("\n}");
    replace_whole(target, &text, false, || true)
}
