//! What keeps a fault or a slow folder of one project from the others.
//!
//! A thread that reads a project's files ticks before each read, so the loop
//! can tell a read that takes long from a job that reads many files. Every
//! such thread runs under `guard`, which catches its panic. The panic hook
//! writes a panic to the log of the project the thread works for,
//! `<vault>/tmp/review-service.log`, and any other to the log of the month,
//! `review-service-<YYYY-MM>.log` in the Compass home. A panic on a thread that
//! no `guard` covers ends the process with exit code 1.

use std::cell::RefCell;
use std::collections::VecDeque;
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::panic::{self, AssertUnwindSafe, Location, PanicHookInfo};
use std::path::{Path, PathBuf};
use std::process;
use std::sync::atomic::{AtomicBool, AtomicU8, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock, PoisonError, TryLockError};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use crate::pypath::normcase;

/// A line of a project's log: when it was said, and what.
type Line = ([u32; 6], String);

/// The longest one read of a project's files may take.
pub const READ_LIMIT: Duration = Duration::from_secs(1);
/// The size past which a project's log is moved aside, as `LOG_BYTES` of
/// `reviewserve.py`.
const LOG_BYTES: u64 = 256 * 1024;
/// How often a fault that repeats is written to the month's log.
const REPEAT: Duration = Duration::from_secs(60);
/// The most faults whose repeats are counted before the idle ones are dropped.
const SEEN_MAX: usize = 64;

/// The Compass home, where the month's log is.
static HOME: OnceLock<PathBuf> = OnceLock::new();
/// One lock for the log of each project, so that two writers do not both move
/// it aside.
static WRITING: Mutex<Vec<(PathBuf, Arc<Mutex<()>>)>> = Mutex::new(Vec::new());
/// The lines each writer apart has still to write, by the project it writes for.
static APART: Mutex<Vec<(OsString, VecDeque<Line>)>> = Mutex::new(Vec::new());
/// The most lines kept for a writer that waits on its folder.
const APART_LINES: usize = 8;
/// The faults lately written to the month's log.
static SEEN: Mutex<Vec<Seen>> = Mutex::new(Vec::new());

thread_local! {
    static CONTEXT: RefCell<Context> = const { RefCell::new(Context::Outside) };
    static PROGRESS: RefCell<Option<Arc<Progress>>> = const { RefCell::new(None) };
}

/// Whom a thread works for, which says where its panic is written.
#[derive(Clone)]
pub enum Context {
    /// No `guard` covers the thread: its panic ends the process, where
    /// `ends_process` says so.
    Outside,
    /// A thread that serves every project.
    Service,
    /// A thread of the project whose `.compass` folder this is.
    Project(PathBuf),
    /// The loop thread while it works for the project of that folder. It opens
    /// no file of a project, so another thread writes the log.
    Loop(PathBuf),
}

/// Runs `work` for `context`; None when it panicked.
pub fn guard<T>(context: Context, work: impl FnOnce() -> T) -> Option<T> {
    let held = CONTEXT.with(|current| current.replace(context));
    let done = panic::catch_unwind(AssertUnwindSafe(work));
    CONTEXT.with(|current| current.replace(held));
    done.ok()
}

/// The stack of a thread that asks for no other size.
pub const WIDE_STACK: usize = 2 * 1024 * 1024;

/// Starts the thread `name` with a stack of `stack` bytes. Every thread starts
/// here, so the binary holds one copy of what the start of one takes.
pub fn spawn(name: &str, stack: usize, work: Box<dyn FnOnce() + Send>) -> io::Result<JoinHandle<()>> {
    thread::Builder::new().name(name.into()).stack_size(stack).spawn(work)
}

/// The time since the first call of this function, in milliseconds, from 1.
fn now_ms() -> u64 {
    static START: OnceLock<Instant> = OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_millis() as u64 + 1
}

/// How far the thread of one job has come, read by the loop.
#[derive(Default)]
pub struct Progress {
    /// The client of the attach has stopped sending: an attach that still waits
    /// for its turn is not started.
    pub left: AtomicBool,
    /// When the thread began its latest read; 0 before its first.
    read_at: AtomicU64,
    /// Whether the folder an attach names has answered.
    pub checked: AtomicBool,
    /// Whether the loop no longer waits for the job.
    pub abandoned: AtomicBool,
    /// Whether an attach has added its project.
    pub committed: AtomicBool,
    /// How a post stands: `OPEN` until its thread claims it or its waiter gives
    /// it up, whichever comes first. It changes once, so a post that was told as
    /// refused stores nothing.
    stage: AtomicU8,
}

const OPEN: u8 = 0;
const CLAIMED: u8 = 1;
const GIVEN_UP: u8 = 2;

impl Progress {
    /// How long until the latest read is over its limit, zero once it is.
    pub fn time_left(&self) -> Duration {
        READ_LIMIT.saturating_sub(self.read_time())
    }

    /// Moves an open post to `stage`; whether it stands there now.
    fn move_to(&self, stage: u8) -> bool {
        match self.stage.compare_exchange(OPEN, stage, Ordering::AcqRel, Ordering::Acquire) {
            Ok(_) => true,
            Err(held) => held == stage,
        }
    }

    /// Whether the waiter of a post may answer it as refused: its thread has not
    /// begun to write and will not.
    pub fn give_up(&self) -> bool {
        self.move_to(GIVEN_UP)
    }

    /// How long the latest read has taken, zero while none is waited for.
    pub fn read_time(&self) -> Duration {
        match self.read_at.load(Ordering::Acquire) {
            0 | RESTING => Duration::ZERO,
            at => Duration::from_millis(now_ms().saturating_sub(at)),
        }
    }
}

/// What `Progress` holds in place of a time while the thread does not read.
pub const RESTING: u64 = u64::MAX;

/// Reports the reads of this thread to `progress`.
pub fn follow(progress: Arc<Progress>) {
    PROGRESS.with(|current| *current.borrow_mut() = Some(progress));
}

/// What this thread reports its reads to.
pub fn progress() -> Option<Arc<Progress>> {
    PROGRESS.with(|current| current.borrow().clone())
}

/// Whether this thread reports its reads.
pub fn is_followed() -> bool {
    PROGRESS.with(|current| current.borrow().is_some())
}

/// Says that a read of a project's files starts, or that a wait goes on.
pub fn tick() {
    PROGRESS.with(|current| {
        if let Some(progress) = current.borrow().as_ref() {
            progress.read_at.store(now_ms(), Ordering::Release);
        }
    });
}

/// Says that the read that began last is over: what the thread does with it is no
/// wait for the project's folder.
pub fn pause() {
    PROGRESS.with(|current| {
        if let Some(progress) = current.borrow().as_ref() {
            progress.read_at.store(RESTING, Ordering::Release);
        }
    });
}

/// Goes before the first write of a post, and may go before each. An error when
/// its waiter gave it up: it must write nothing then.
pub fn claim() -> io::Result<()> {
    go_on_if(|progress| progress.move_to(CLAIMED))
}

/// An error when the waiter of this thread's post gave it up: it has nothing to
/// wait for any more.
pub fn check_wanted() -> io::Result<()> {
    go_on_if(|progress| progress.stage.load(Ordering::Acquire) != GIVEN_UP)
}

fn go_on_if(may: fn(&Progress) -> bool) -> io::Result<()> {
    let may = progress().is_none_or(|progress| may(&progress));
    if may { Ok(()) } else { Err(io::Error::other("the request was answered as refused")) }
}

/// Says that the thread with the place `own` in `reads` starts a read, or with
/// `is_over` that it does no more. Several threads read for the one job of
/// `progress`, which then tells of the read that has taken longest.
pub fn tick_beside(progress: &Progress, reads: &[AtomicU64], own: usize, is_over: bool) {
    reads[own].store(if is_over { RESTING } else { now_ms() }, Ordering::SeqCst);
    let oldest = reads.iter().map(|at| at.load(Ordering::SeqCst)).min().unwrap_or(RESTING);
    progress.read_at.store(oldest, Ordering::Release);
}

/// Sleeps for `time` while another program holds a lock: no read waits for the
/// project's folder meanwhile, however long the thread goes on resting.
pub fn rest(time: Duration) {
    pause();
    thread::sleep(time);
    tick();
}

// -- the logs -----------------------------------------------------------------

/// The local date and time: year, month, day, hour, minute, second.
#[cfg(windows)]
pub fn local_time() -> [u32; 6] {
    use windows_sys::Win32::System::SystemInformation::GetLocalTime;

    // SAFETY: the call fills the structure it is given.
    let at = unsafe {
        let mut at = std::mem::zeroed();
        GetLocalTime(&mut at);
        at
    };
    [at.wYear, at.wMonth, at.wDay, at.wHour, at.wMinute, at.wSecond].map(u32::from)
}

#[cfg(not(windows))]
pub fn local_time() -> [u32; 6] {
    // SAFETY: both calls take pointers to locals.
    let at = unsafe {
        let now = libc::time(std::ptr::null_mut());
        let mut at: libc::tm = std::mem::zeroed();
        libc::localtime_r(&now, &mut at);
        at
    };
    [at.tm_year + 1900, at.tm_mon + 1, at.tm_mday, at.tm_hour, at.tm_min, at.tm_sec].map(|part| part as u32)
}

/// `message` as one line that starts with the time.
fn format_line(at: [u32; 6], message: &str) -> String {
    let [year, month, day, hour, minute, second] = at;
    let message = message.replace(['\r', '\n'], " ");
    format!("{year:04}-{month:02}-{day:02} {hour:02}:{minute:02}:{second:02} {message}\n")
}

fn append(path: &Path, line: &str) -> io::Result<()> {
    OpenOptions::new().append(true).create(true).open(path)?.write_all(line.as_bytes())
}

/// The lock of the log of the project at `vault`.
fn lock_of(vault: &Path) -> Arc<Mutex<()>> {
    let mut locks = WRITING.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some((_, lock)) = locks.iter().find(|(held, _)| held == vault) {
        return Arc::clone(lock);
    }
    let lock = Arc::default();
    locks.push((vault.to_path_buf(), Arc::clone(&lock)));
    lock
}

/// Writes `message` to the log of the project at `vault`, which moves to
/// `<name>.1` first when the line would take it past `LOG_BYTES`, as
/// `rotate_log` of `reviewserve.py` does. A log that cannot be written is left.
fn write_project(vault: &Path, at: [u32; 6], message: &str) {
    let lock = lock_of(vault);
    let _held = lock.lock().unwrap_or_else(PoisonError::into_inner);
    let folder = vault.join("tmp");
    // A vault that is gone is not made again.
    let _ = fs::create_dir(&folder);
    let path = folder.join("review-service.log");
    let line = format_line(at, message);
    if let Ok(held) = fs::metadata(&path)
        && held.len() > 0
        && held.len() + line.len() as u64 > LOG_BYTES
    {
        let _ = fs::rename(&path, folder.join("review-service.log.1"));
    }
    let _ = append(&path, &line);
}

/// `write_project` on a thread of its own, for a caller that opens no file of a
/// project. One such thread at a time writes for a vault folder, as its path is
/// spelled: while it waits on the folder, up to `APART_LINES` lines wait for it
/// and later ones are dropped.
pub fn write_project_apart(vault: PathBuf, message: String) {
    let name = normcase(vault.components().collect::<PathBuf>().as_os_str());
    let line = (local_time(), message);
    let mut apart = APART.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some((_, waiting)) = apart.iter_mut().find(|(held, _)| *held == name) {
        if waiting.len() < APART_LINES {
            waiting.push_back(line);
        }
        return;
    }
    apart.push((name.clone(), VecDeque::from([line])));
    drop(apart);
    let of = name.clone();
    if spawn("log", WIDE_STACK, Box::new(move || write_waiting(&vault, &of))).is_err() {
        APART.lock().unwrap_or_else(PoisonError::into_inner).retain(|(held, _)| *held != name);
    }
}

/// Writes the lines that wait for the log of the project at `vault`, known as
/// `name`, until none is left.
fn write_waiting(vault: &Path, name: &OsString) {
    loop {
        let (at, message) = {
            let mut apart = APART.lock().unwrap_or_else(PoisonError::into_inner);
            let Some(place) = apart.iter().position(|(held, _)| held == name) else {
                return;
            };
            let Some(line) = apart[place].1.pop_front() else {
                apart.swap_remove(place);
                return;
            };
            line
        };
        write_project(vault, at, &message);
    }
}

/// One fault of the month's log: a message and the source line that reported it.
struct Seen {
    message: String,
    place: String,
    written: Instant,
    /// The repeats since it was last written.
    repeats: u64,
}

fn write_month(message: &str) {
    let Some(home) = HOME.get() else {
        return;
    };
    let at = local_time();
    let name = format!("review-service-{:04}-{:02}.log", at[0], at[1]);
    let _ = append(&home.join(name), &format_line(at, message));
}

fn write_fault(message: &str, place: &str, times: u64) {
    let count = if times > 1 { format!(" ({times} times)") } else { String::new() };
    write_month(&format!("{message} [{place}]{count}"));
}

/// Writes a fault to the month's log, and a fault that repeats once in `REPEAT`
/// with its count.
fn note(seen: &mut Vec<Seen>, message: &str, place: &str) {
    let now = Instant::now();
    match seen.iter_mut().find(|held| held.message == message && held.place == place) {
        Some(held) if now.duration_since(held.written) < REPEAT => held.repeats += 1,
        Some(held) => {
            write_fault(message, place, held.repeats + 1);
            held.written = now;
            held.repeats = 0;
        }
        None => {
            if seen.len() >= SEEN_MAX {
                seen.retain(|held| held.repeats > 0 || now.duration_since(held.written) < REPEAT);
            }
            write_fault(message, place, 1);
            seen.push(Seen { message: message.to_string(), place: place.to_string(), written: now, repeats: 0 });
        }
    }
}

/// Writes an error of the process to the month's log.
#[track_caller]
pub fn report(message: &str) {
    let at = Location::caller();
    note(&mut SEEN.lock().unwrap_or_else(PoisonError::into_inner), message, &format!("{}:{}", at.file(), at.line()));
}

/// Writes the counts of the repeats whose time has come, or with `all` every
/// count, and returns when the next one comes.
pub fn flush_repeats(now: Instant, all: bool) -> Option<Instant> {
    let mut seen = SEEN.lock().unwrap_or_else(PoisonError::into_inner);
    for held in seen.iter_mut().filter(|held| held.repeats > 0) {
        if all || now.duration_since(held.written) >= REPEAT {
            write_fault(&held.message, &held.place, held.repeats);
            held.written = now;
            held.repeats = 0;
        }
    }
    seen.iter().filter(|held| held.repeats > 0).map(|held| held.written + REPEAT).min()
}

// -- panics -------------------------------------------------------------------

fn on_panic(info: &PanicHookInfo<'_>) {
    let payload = info.payload();
    let text = payload
        .downcast_ref::<&str>()
        .copied()
        .or_else(|| payload.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("no message");
    let place = info.location().map_or_else(String::new, |at| format!("{}:{}", at.file(), at.line()));
    let message = format!("panic in thread {}: {text}", thread::current().name().unwrap_or("unnamed"));
    let line = format!("{message} [{place}]");
    let context = CONTEXT.try_with(|current| current.borrow().clone()).unwrap_or(Context::Outside);
    match context {
        Context::Project(vault) => write_project(&vault, local_time(), &line),
        Context::Loop(vault) => write_project_apart(vault, line),
        Context::Service | Context::Outside => {
            // A panic while the counts are held would wait for itself.
            match SEEN.try_lock() {
                Ok(mut seen) => note(&mut seen, &message, &place),
                Err(TryLockError::Poisoned(held)) => note(&mut held.into_inner(), &message, &place),
                Err(TryLockError::WouldBlock) => write_fault(&message, &place, 1),
            }
            if matches!(context, Context::Outside) && ends_process(thread::current().name()) {
                process::exit(1);
            }
        }
    }
}

/// Whether a panic on the thread `name`, which no `guard` covers, ends the
/// process. The thread of `notify`'s inotify watcher ends alone: the folder
/// watch finds its watcher gone and starts another. A dead FSEvents thread
/// leaves its watcher looking alive, so its panic ends the process.
pub fn ends_process(name: Option<&str>) -> bool {
    name != Some("notify-rs inotify loop")
}

/// Writes every panic of the process from here on, with the month's log in the
/// Compass home `home`.
pub fn install(home: &Path) {
    let _ = HOME.set(home.to_path_buf());
    panic::set_hook(Box::new(on_panic));
}

/// The faults a test asks for, by a review id or by the name of a project's
/// folder, and the routes by which it reaches the lanes, a file part, a held
/// connection and the asset folder.
#[cfg(feature = "fault-injection")]
pub mod inject {
    use std::fs::{self, File, OpenOptions};
    use std::io::{self, Write};
    use std::path::Path;
    use std::thread;
    use std::time::Duration;

    use crate::http::write_stream_head;
    use crate::project::{FilePart, Table};
    use crate::routes::{Access, Body, Call, Check, Ground, Hold, Lane, News, Route, Run, Served, Shape};
    use crate::server::Answer;

    const fn row(method: &'static str, shape: Shape, lane: Lane, body: Body, run: Run) -> Route {
        Route { method, shape, access: Access::Token, lane, body, run }
    }

    pub const ROUTES: &[Route] = &[
        row("POST", Shape::Bar("fault-write"), Lane::Write, Body::Open(1024 * 1024), write),
        row("POST", Shape::Bar("fault-write-large"), Lane::Write, Body::Open(4 * 1024 * 1024), write),
        row("GET", Shape::Bar("fault-part"), Lane::Page, Body::None, send_part),
        row("GET", Shape::Bar("fault-asset"), Lane::Page, Body::None, send_asset),
        row("GET", Shape::Page("fault-held"), Lane::Read, Body::None, hold),
    ];

    /// The value of `name` in the query of `call`, taken as it is written.
    fn field<'a>(call: &'a Call<'_>, name: &str) -> Option<&'a str> {
        let mut fields = call.request.query.split('&').filter_map(|field| field.split_once('='));
        fields.find(|(held, _)| *held == name).map(|(_, value)| value)
    }

    fn fail(error: io::Error) -> Answer {
        Answer::refusal_with(500, &error.to_string())
    }

    /// Writes the name of the post, waits while its gate exists as for a lock,
    /// and reads a file of the project.
    fn write(call: &mut Call<'_>) -> Result<Served, Answer> {
        let tmp = call.ground.project.vault.join("tmp");
        let body = &call.request.body;
        let first = body.split(|&byte| byte == b'\n').next().unwrap_or_default();
        let name = String::from_utf8_lossy(first).into_owned();
        let started = OpenOptions::new().append(true).create(true).open(tmp.join("fault-started"));
        started.and_then(|mut file| file.write_all(format!("{name}\n").as_bytes())).map_err(fail)?;
        let gate = tmp.join("fault-gates").join(&name);
        while gate.exists() {
            super::rest(Duration::from_millis(50));
        }
        super::tick();
        let _ = fs::read(tmp.join("fault-read"));
        let size = body.len();
        call.ground.wakes = true;
        Ok(Served::Answer(Answer::json(format!("{{\"size\": {size}}}"))))
    }

    fn send_part(call: &mut Call<'_>) -> Result<Served, Answer> {
        let path = call.ground.project.vault.join("tmp").join(field(call, "file").unwrap_or_default());
        let file = File::open(&path).map_err(fail)?;
        let size = file.metadata().map_err(fail)?.len();
        let number = |name| field(call, name).and_then(|value| value.parse().ok());
        let (first, count) = (number("first").unwrap_or(0), number("count").unwrap_or(size));
        let part = FilePart::new(path, file, first, count).map_err(fail)?;
        Ok(Served::File(Answer { kind: "application/octet-stream", ..Answer::refusal(200) }, part))
    }

    fn send_asset(call: &mut Call<'_>) -> Result<Served, Answer> {
        let folder = call.ground.project.assets.open();
        let body = folder.and_then(|folder| folder.read(field(call, "file").unwrap_or_default())).map_err(fail)?;
        Ok(Served::Answer(Answer { kind: "application/octet-stream", body, ..Answer::refusal(200) }))
    }

    /// Tells its page of each check, and adds a line to `tmp/fault-left` when the
    /// page has left.
    struct Teller {
        again: Option<Duration>,
    }

    impl Check for Teller {
        fn check(&mut self, ground: &mut Ground<'_>) -> News {
            let ends = ground.project.vault.join("tmp").join("fault-end").exists();
            let bytes = if ends { b"data: end\n\n".to_vec() } else { b"data: check\n\n".to_vec() };
            News { bytes, ends, again: self.again }
        }

        fn leave(&mut self, ground: &mut Ground<'_>) {
            let left = ground.project.vault.join("tmp").join("fault-left");
            let file = OpenOptions::new().append(true).create(true).open(left);
            let _ = file.and_then(|mut file| file.write_all(b"left\n"));
        }
    }

    fn hold(call: &mut Call<'_>) -> Result<Served, Answer> {
        let folder = crate::events::find_page_folder(call)?;
        let again = field(call, "again").and_then(|value| value.parse().ok()).map(Duration::from_millis);
        let mut opening = Vec::new();
        write_stream_head(&mut opening, "");
        Ok(Served::Hold(Hold { folder, opening, check: Box::new(Teller { again }) }))
    }

    /// `bytes` are about to be written to `file`, opened from `path`. The file
    /// `fault-full` of its folder holds how many more are written whole there; at
    /// 0 the first half of `bytes` is written and the disk is full. The file
    /// `fault-hang` holds for how many milliseconds the disk does not answer.
    pub fn at_write(path: &Path, file: &mut File, bytes: &[u8]) -> io::Result<()> {
        let read = |marker: &Path| fs::read_to_string(marker).ok()?.parse::<u32>().ok();
        if let Some(time) = read(&path.with_file_name("fault-hang")) {
            thread::sleep(Duration::from_millis(time.into()));
        }
        let marker = path.with_file_name("fault-full");
        let Some(left) = read(&marker) else {
            return Ok(());
        };
        if left > 0 {
            return fs::write(&marker, (left - 1).to_string());
        }
        file.write_all(&bytes[..bytes.len() / 2])?;
        Err(io::ErrorKind::StorageFull.into())
    }

    /// The next part of the file `path` is being read.
    pub fn at_part(path: &Path) {
        if path.file_name().is_some_and(|name| name.to_string_lossy().starts_with("fault-slow")) {
            thread::sleep(Duration::from_millis(400));
        }
    }

    /// A request file is being read.
    pub fn at_read(path: &Path) {
        match path.file_name().and_then(|name| name.to_str()) {
            Some("fault-panic-list.request.json") => panic!("fault-injection: fault-panic-list"),
            Some("fault-sleep-list.request.json") => thread::sleep(Duration::from_secs(30)),
            _ => {}
        }
    }

    /// A page of the review `id` is being handled.
    pub fn at_page(id: &str, table: &Table) {
        match id {
            "fault-panic-handler" => panic!("fault-injection: fault-panic-handler"),
            "fault-panic-locked" => {
                let _held = table.lock();
                panic!("fault-injection: fault-panic-locked");
            }
            _ => {}
        }
    }

    /// The watch saw the file `name` change.
    pub fn at_change(name: &str) {
        if name.starts_with("fault-panic-watch") {
            panic!("fault-injection: fault-panic-watch");
        }
    }

    /// The recorded vault folder `vault` is being looked at.
    pub fn at_look(vault: &Path) {
        if is_in(vault, "fault-slow-look") {
            thread::sleep(Duration::from_secs(30));
        }
    }

    /// The main port was asked for `path`.
    pub fn at_main_request(path: &str) {
        if path.starts_with("/r/fault-panic-process/") {
            panic!("fault-injection: fault-panic-process");
        }
    }

    /// The loop begins a look at the project folder `folder` for the main page.
    pub fn at_main_page(folder: &Path) {
        if folder.file_name().is_some_and(|name| name == "fault-panic-main-page") {
            panic!("fault-injection: fault-panic-main-page");
        }
    }

    /// The loop takes a request for a page of the review `id`.
    pub fn at_loop(id: &str) {
        if id == "fault-panic-loop" {
            panic!("fault-injection: fault-panic-loop");
        }
    }

    /// Whether the project of the `.compass` folder `vault` is in a folder
    /// named `name`.
    fn is_in(vault: &Path, name: &str) -> bool {
        vault.parent().and_then(Path::file_name).is_some_and(|held| held == name)
    }

    /// An attach is about to check the folder of `vault`: several reads, each
    /// just within its limit.
    pub fn at_attach_check(vault: &Path) {
        if is_in(vault, "fault-slow-attach") {
            for _ in 0..4 {
                super::tick();
                thread::sleep(Duration::from_millis(850));
            }
        }
    }

    /// An attach has taken its turn on the project of `vault`.
    pub fn at_attach(vault: &Path) {
        if is_in(vault, "fault-panic-attach") {
            panic!("fault-injection: fault-panic-attach");
        }
    }

    /// The loop has added the project of `vault`.
    pub fn at_serve(vault: &Path) {
        if is_in(vault, "fault-panic-serve") {
            panic!("fault-injection: fault-panic-serve");
        }
    }

    /// The loop runs the timers of the project of `vault`.
    pub fn at_timer(vault: &Path) {
        if is_in(vault, "fault-panic-timer") {
            panic!("fault-injection: fault-panic-timer");
        }
    }
}

/// No fault is asked for.
#[cfg(not(feature = "fault-injection"))]
pub mod inject {
    use std::fs::File;
    use std::io;
    use std::path::Path;

    use crate::project::Table;
    use crate::routes::Route;

    pub const ROUTES: &[Route] = &[];

    pub fn at_write(_: &Path, _: &mut File, _: &[u8]) -> io::Result<()> {
        Ok(())
    }

    pub fn at_part(_: &Path) {}
    pub fn at_read(_: &Path) {}
    pub fn at_look(_: &Path) {}
    pub fn at_page(_: &str, _: &Table) {}
    pub fn at_change(_: &str) {}
    pub fn at_main_request(_: &str) {}
    pub fn at_main_page(_: &Path) {}
    pub fn at_loop(_: &str) {}
    pub fn at_attach_check(_: &Path) {}
    pub fn at_attach(_: &Path) {}
    pub fn at_serve(_: &Path) {}
    pub fn at_timer(_: &Path) {}
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;
    use std::time::Duration;

    use super::{
        Progress, READ_LIMIT, RESTING, check_wanted, claim, ends_process, follow, now_ms, pause, rest, tick,
        tick_beside,
    };

    #[test]
    fn a_post_is_claimed_or_given_up_and_never_both() {
        assert!(claim().is_ok(), "a thread with no waiter writes");
        for _ in 0..200 {
            let progress = Arc::new(Progress::default());
            let held = Arc::clone(&progress);
            let thread = std::thread::spawn(move || {
                follow(held);
                [claim().is_ok(), check_wanted().is_ok()]
            });
            let is_given_up = progress.give_up();
            assert_eq!(thread.join().unwrap(), [!is_given_up; 2]);
            assert_eq!(progress.give_up(), is_given_up);
        }
    }

    #[test]
    fn the_work_after_a_read_does_not_run_its_time_out() {
        let progress = Arc::new(Progress::default());
        follow(Arc::clone(&progress));
        tick();
        pause();
        std::thread::sleep(Duration::from_millis(30));
        assert_eq!(progress.read_time(), Duration::ZERO);
    }

    #[test]
    fn a_read_that_hangs_shows_while_other_threads_of_its_job_go_on() {
        let progress = Progress::default();
        let reads = [const { std::sync::atomic::AtomicU64::new(RESTING) }; 3];
        tick_beside(&progress, &reads, 0, false);
        for _ in 0..4 {
            std::thread::sleep(Duration::from_millis(20));
            tick_beside(&progress, &reads, 1, false);
        }
        assert!(progress.read_time() >= Duration::from_millis(60), "{:?}", progress.read_time());
        tick_beside(&progress, &reads, 0, true);
        tick_beside(&progress, &reads, 1, true);
        assert_eq!(progress.read_time(), Duration::ZERO);
    }

    #[test]
    fn a_rest_for_a_lock_does_not_run_the_time_of_a_read_out() {
        now_ms();
        let progress = Arc::new(Progress::default());
        let held = Arc::clone(&progress);
        let thread = std::thread::spawn(move || {
            follow(held);
            tick();
            rest(READ_LIMIT + Duration::from_millis(400));
            std::thread::sleep(READ_LIMIT + Duration::from_millis(400));
        });
        std::thread::sleep(READ_LIMIT + Duration::from_millis(200));
        assert!(!progress.time_left().is_zero(), "the rest counted as a read");
        thread.join().unwrap();
        assert!(progress.time_left().is_zero(), "the read after the rest is not timed");
    }

    #[test]
    fn only_a_panic_of_the_inotify_thread_leaves_the_process_running() {
        assert!(!ends_process(Some("notify-rs inotify loop")));
        for name in [Some("notify-rs fsevents loop"), Some("main"), None] {
            assert!(ends_process(name), "{name:?}");
        }
    }
}
