//! The projects the service serves, each with a port and a secret of its own.
//! Every read of a project's files runs away from the server loop: each attach
//! on a thread of its own, and the reading of an attached project by its
//! worker, one job at a time, by the thread of a post or by one of `apart`.
//! Attaches of one project take turns, those that spell its vault alike in the
//! order they arrive, and no attach takes a turn behind another project. Each
//! thread reports its reads, so the loop tells a folder that does not answer
//! and goes on without it. No handle on a project's folder is kept.

use std::collections::{HashMap, HashSet, VecDeque};
use std::ffi::OsString;
use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::mem::{self, ManuallyDrop};
use std::net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream};
#[cfg(unix)]
use std::os::fd::{AsRawFd, FromRawFd};
#[cfg(windows)]
use std::os::windows::io::{AsRawHandle, AsRawSocket, FromRawSocket};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use mio::{Token, Waker};

use crate::assets::Assets;
use crate::fault::{self, Context, Progress, READ_LIMIT};
use crate::http::Request;
use crate::pypath::{Resolver, normcase, plain};
use crate::pyvalue::{from_os, to_os};
use crate::queue::Sender;
use crate::routes::{Address, Call, Check, Ground, Hold, Lane, News, Route, Served};
use crate::server::Answer;
use crate::session::Sessions;
use crate::timers::Open;
use crate::viewers::Viewers;
use crate::waiting::{OpenReviews, Project};
use crate::waitlist::WaitingList;
use crate::{proof, records};

/// The ports searched from the first one, as `PORT_TRIES` of `reviewserve.py`.
const PORT_TRIES: u16 = 200;
/// How long an attach waits for its project's own port, which the closing
/// connections of a service before it can hold for a moment.
const HELD_PORT: Duration = Duration::from_secs(2);
/// The same for a project handed on, whose attach no client waits for. A client
/// that attaches the project meanwhile waits behind it and then for its own
/// attach, so the waits of both together stay below the `ATTACH_SECONDS` of
/// `reviewmachine.py`.
const HANDED_ON_PORT: Duration = Duration::from_secs(10);
/// The longest an attach may take to learn that its folder answers.
const CHECK_LIMIT: Duration = Duration::from_secs(2);
/// The longest one read may take for what a person looks at, and the longest a
/// request for it waits behind a read that is over `READ_LIMIT`.
pub const PAGE_LIMIT: Duration = Duration::from_secs(10);
/// The stack of a thread that reads a project's files.
pub const STACK: usize = 512 * 1024;
/// The most attaches the loop waits for at once.
const MAX_ATTACHES: usize = 64;
/// The most given-up attaches whose threads still run that take no place of
/// `MAX_ATTACHES`.
const MAX_GIVEN_UP: usize = 64;
/// The longest a program on a port is given to prove a project's secret when the
/// process recorded for the port has ended, or when a timer asks.
const PROOF_WAIT: Duration = Duration::from_secs(2);
/// The same in one attach for the programs whose recorded processes run: a
/// service can be slow to answer.
const LIVE_PROOF_WAIT: Duration = Duration::from_secs(6);
/// The longest one step of that proof blocks, below the limit of a read.
const PROOF_STEP: Duration = Duration::from_millis(500);
/// The most bytes read of the answer that carries the proof.
const PROOF_ANSWER: usize = 4096;

/// The connection of the client that waits for an attach, which the attach's
/// thread looks at just before it writes. The loop closes this before it closes
/// the connection, so the handle is open whenever it is looked at.
pub struct Caller(Mutex<Option<ManuallyDrop<TcpStream>>>);

impl Caller {
    pub fn of(stream: &mio::net::TcpStream) -> Arc<Self> {
        // SAFETY: the handle stays owned by `stream`, and this view of it is
        // never dropped.
        #[cfg(windows)]
        let view = unsafe { TcpStream::from_raw_socket(stream.as_raw_socket()) };
        // SAFETY: as above.
        #[cfg(unix)]
        let view = unsafe { TcpStream::from_raw_fd(stream.as_raw_fd()) };
        Arc::new(Self(Mutex::new(Some(ManuallyDrop::new(view)))))
    }

    pub fn close(&self) {
        *self.0.lock().unwrap_or_else(PoisonError::into_inner) = None;
    }

    /// Whether the client has closed the connection or stopped sending.
    fn is_gone(&self) -> bool {
        match self.0.lock().unwrap_or_else(PoisonError::into_inner).as_ref() {
            None => true,
            Some(stream) => match stream.peek(&mut [0]) {
                Ok(read) => read == 0,
                Err(error) => !matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted),
            },
        }
    }
}

/// Whether a process with the id `pid` runs; one that may not be asked about
/// counts as running.
#[cfg(windows)]
pub fn is_running(pid: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, ERROR_ACCESS_DENIED, GetLastError, STILL_ACTIVE};
    use windows_sys::Win32::System::Threading::{GetExitCodeProcess, OpenProcess, PROCESS_QUERY_LIMITED_INFORMATION};

    // SAFETY: the handle is used only while it is open, and `code` is a local.
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if process.is_null() {
            return GetLastError() == ERROR_ACCESS_DENIED;
        }
        let mut code = 0;
        let running = GetExitCodeProcess(process, &mut code) == 0 || code == STILL_ACTIVE as u32;
        CloseHandle(process);
        running
    }
}

#[cfg(not(windows))]
pub fn is_running(pid: u32) -> bool {
    let Ok(pid) = libc::pid_t::try_from(pid) else {
        return false;
    };
    // SAFETY: signal 0 sends nothing.
    pid > 0 && (unsafe { libc::kill(pid, 0) } == 0 || io::Error::last_os_error().raw_os_error() == Some(libc::EPERM))
}

/// Whether the program on `port` of 127.0.0.1 proves that it holds `secret`, as
/// the answer to `/ping` of a service does, within `wait`. With `is_live` the
/// process recorded for the port runs: the proof without a nonce, which never
/// changes, is taken, and a connection that is not made is tried again while a
/// program holds the port.
fn proves_secret(port: u16, secret: &str, is_live: bool, wait: Duration) -> bool {
    let Ok(nonce) = proof::new_secret().map(|word| word.replace(['-', '_'], "0")) else {
        return false;
    };
    let deadline = Instant::now() + wait;
    let address = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = loop {
        fault::tick();
        match TcpStream::connect_timeout(&address, PROOF_STEP) {
            Ok(stream) => break stream,
            Err(_) if is_live && Instant::now() < deadline && open_listener(port).is_err() => {
                thread::sleep(Duration::from_millis(50));
            }
            Err(_) => return false,
        }
    };
    let request = format!("GET /ping?nonce={nonce} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    if stream.set_read_timeout(Some(PROOF_STEP)).is_err() || stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut wanted = vec![proof::ping_proof(secret, &nonce)];
    wanted.extend(is_live.then(|| proof::fixed_ping_proof(secret)));
    let (mut answer, mut chunk) = (Vec::new(), [0u8; 1024]);
    while answer.len() < PROOF_ANSWER && Instant::now() < deadline {
        fault::tick();
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(read) => answer.extend_from_slice(&chunk[..read]),
            Err(error) if matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut) => {}
            Err(_) => break,
        }
        let text = String::from_utf8_lossy(&answer);
        if wanted.iter().any(|proof| text.contains(proof)) {
            return true;
        }
    }
    false
}

/// Whether the `serve.json` of the project at `vault` names a port that this
/// service serves nothing on, where a program proves the file's secret: another
/// live service of the project. Those whose recorded processes run are given
/// `live_wait` together to prove it. The file is read again after each program
/// that did not, since another service can write it meanwhile. The error is of
/// a file that could not be read.
fn is_taken_by_another(vault: &Path, table: &Table, live_wait: Duration) -> io::Result<bool> {
    let deadline = Instant::now() + live_wait;
    let mut asked = None;
    loop {
        let info = records::read_info(vault)?;
        let (Some(port), Some(secret)) = (info.port, info.secret) else {
            return Ok(false);
        };
        let named = Some((port, secret.clone(), info.pid));
        let ours = table.lock().held().any(|held| held.port == port);
        let left = deadline.saturating_duration_since(Instant::now());
        if ours || named == asked || left.is_zero() {
            return Ok(false);
        }
        // The file of a project this process released names this process.
        let is_live = info.pid.is_some_and(|pid| pid != std::process::id() && is_running(pid));
        if proves_secret(port, &secret, is_live, if is_live { left } else { left.min(PROOF_WAIT) }) {
            return Ok(true);
        }
        asked = named;
    }
}

/// What the attached project keeps: its port and its secret.
pub struct Held {
    pub port: u16,
    pub secret: String,
}

/// The projects of the table, by the form that every spelling of a vault shares.
#[derive(Default)]
pub struct Entries {
    /// The attached projects.
    pub served: HashMap<OsString, Held>,
    /// The projects an attach is at work on.
    adding: HashMap<OsString, Adding>,
}

/// The attach at work on one project.
struct Adding {
    /// The port and the secret the project is to be served with, once chosen.
    held: Option<Held>,
    progress: Arc<Progress>,
}

impl Entries {
    /// The projects that hold a port and a secret.
    fn held(&self) -> impl Iterator<Item = &Held> {
        self.served.values().chain(self.adding.values().filter_map(|adding| adding.held.as_ref()))
    }
}

#[derive(Clone, Default)]
pub struct Table(Arc<Mutex<Entries>>);

impl Table {
    pub fn lock(&self) -> MutexGuard<'_, Entries> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Stops the wait for the attach of `progress`; false when it has added
    /// its project.
    pub fn abandon(&self, progress: &Progress) -> bool {
        let _entries = self.lock();
        if progress.committed.load(Ordering::Acquire) {
            return false;
        }
        progress.abandoned.store(true, Ordering::Release);
        true
    }
}

/// The claim of one attach on its project, given up when it is dropped.
struct Claim<'a> {
    table: &'a Table,
    key: &'a OsString,
}

impl Drop for Claim<'_> {
    fn drop(&mut self) {
        self.table.lock().adding.remove(self.key);
    }
}

/// A project that was just added, listening on its port.
pub struct Attached {
    pub key: OsString,
    /// The `.compass` folder, resolved.
    pub vault: PathBuf,
    pub port: u16,
    pub secret: String,
    pub listener: TcpListener,
}

pub enum Outcome {
    Attached(Attached),
    /// The project, by its key in the table, was attached before.
    Known(OsString),
    /// The project, attached before, has another live service now, which keeps
    /// it.
    Taken(OsString),
    /// The status to refuse with.
    Refused(u16),
}

/// What adding a project came to.
enum Added {
    Listening(u16, String, TcpListener),
    /// The attach was given up, or its client has gone.
    Dropped,
    /// Another live service has the project.
    Taken,
}

pub struct Attacher {
    /// The Compass home.
    pub home: PathBuf,
    /// The first port a project can be given.
    pub first_port: u16,
    pub table: Table,
}

impl Attacher {
    /// Adds the project whose `.compass` folder is `vault`, a held string, for
    /// the client `caller`, None when no client waits.
    pub fn attach(&self, vault: &str, progress: &Arc<Progress>, caller: Option<&Caller>) -> Outcome {
        let written = PathBuf::from(to_os(vault));
        fault::inject::at_attach_check(&written);
        let Some(folder) = written.is_absolute().then(|| resolve(&written)).flatten() else {
            progress.checked.store(true, Ordering::Release);
            // A project handed on, which no client waits for, is gone only where
            // that is known: a share can be away for a moment.
            fault::tick();
            let away = caller.is_none() && !records::is_known_gone(vault);
            return Outcome::Refused(if away { 503 } else { 404 });
        };
        let key = Resolver::default().key(&folder);
        // Attaches of one project, however its vault is spelled, take turns.
        loop {
            if progress.abandoned.load(Ordering::Acquire) {
                return Outcome::Refused(503);
            }
            {
                let mut entries = self.table.lock();
                match entries.adding.get(&key) {
                    None => {
                        let adding = Adding { held: None, progress: Arc::clone(progress) };
                        entries.adding.insert(key.clone(), adding);
                        break;
                    }
                    Some(holder) if holder.progress.abandoned.load(Ordering::Acquire) => return Outcome::Refused(503),
                    Some(_) => {}
                }
            }
            if progress.left.load(Ordering::Acquire) {
                return Outcome::Refused(503);
            }
            // The folder has answered; the wait is for its own project.
            progress.checked.store(true, Ordering::Release);
            fault::tick();
            thread::sleep(Duration::from_millis(5));
        }
        let _claim = Claim { table: &self.table, key: &key };
        fault::inject::at_attach(&written);
        let known = self.table.lock().served.get(&key).map(|held| (held.port, held.secret.clone()));
        if let Some((port, secret)) = known {
            return self.confirm(&folder, key.clone(), port, &secret, progress, caller);
        }
        match self.add(&folder, &key, progress, caller) {
            Ok(Added::Listening(port, secret, listener)) => {
                let mut entries = self.table.lock();
                if progress.abandoned.load(Ordering::Acquire) {
                    return Outcome::Refused(503);
                }
                progress.committed.store(true, Ordering::Release);
                entries.served.insert(key.clone(), Held { port, secret: secret.clone() });
                Outcome::Attached(Attached { key: key.clone(), vault: folder, port, secret, listener })
            }
            Ok(Added::Dropped) => Outcome::Refused(503),
            Ok(Added::Taken) => Outcome::Refused(409),
            // A read or a write of a given-up attach that was cancelled is no fault.
            Err(_) if progress.abandoned.load(Ordering::Acquire) => Outcome::Refused(503),
            Err(error) => refuse("attach", &folder, &error),
        }
    }

    /// Writes again what the attached project at `folder` lost of its
    /// `serve.json` and its entry of the port record. The entry is written under
    /// the record's lock, so the answer waits for the writers that hold it, for
    /// as long as the lock is waited for.
    fn confirm(
        &self,
        folder: &Path,
        key: OsString,
        port: u16,
        secret: &str,
        progress: &Progress,
        caller: Option<&Caller>,
    ) -> Outcome {
        let read = records::read_info(folder);
        progress.checked.store(true, Ordering::Release);
        if progress.abandoned.load(Ordering::Acquire) {
            return Outcome::Refused(503);
        }
        let looked = read.and_then(|info| {
            let taken = info.port != Some(port) && is_taken_by_another(folder, &self.table, LIVE_PROOF_WAIT)?;
            Ok((info, taken))
        });
        let info = match looked {
            Ok((info, false)) => info,
            Ok((_, true)) => return Outcome::Taken(key),
            Err(_) if progress.abandoned.load(Ordering::Acquire) => return Outcome::Refused(503),
            Err(error) => return refuse("attach", folder, &error),
        };
        if caller.is_some_and(Caller::is_gone) {
            return Outcome::Refused(503);
        }
        // A `serve.json` that is gone or names anything else is written again.
        if !info.names(port, secret)
            && let Err(error) = records::write_info(folder, port, secret)
        {
            // A write of a given-up attach that was cancelled is no fault.
            if progress.abandoned.load(Ordering::Acquire) {
                return Outcome::Refused(503);
            }
            return refuse("serve.json", folder, &error);
        }
        // A record that cannot be written costs only the reservation.
        if let Err(error) = records::reserve_port(&self.home, &from_os(folder.as_os_str()), port) {
            fault::report(&format!("port record: {error}"));
        }
        Outcome::Known(key)
    }

    /// Binds the port of the project at `folder` and writes its `serve.json`
    /// and its entry of the port record. An attach that is given up before one
    /// of these writes does not make it. Just before `serve.json` is written, an
    /// attach whose client has gone, or whose project another live service has
    /// taken, is dropped and its port is let go.
    fn add(
        &self,
        folder: &Path,
        key: &OsString,
        progress: &Arc<Progress>,
        caller: Option<&Caller>,
    ) -> io::Result<Added> {
        let read = records::read_info(folder);
        progress.checked.store(true, Ordering::Release);
        if progress.abandoned.load(Ordering::Acquire) {
            return Ok(Added::Dropped);
        }
        let info = read?;
        let name = from_os(folder.as_os_str());
        let kept = records::kept_ports(&self.home);
        let own = info.port.or_else(|| kept.iter().find(|(vault, _)| *vault == name).map(|&(_, port)| port));
        let others: HashSet<u16> = kept.iter().filter(|(vault, _)| *vault != name).map(|&(_, port)| port).collect();
        let fresh = proof::new_secret()?;
        let source = info.port;
        // A copied project folder brings the `serve.json` of its source, which
        // names the port and the secret the source is served with. The copy is
        // given a secret of its own.
        let claim = |entries: &mut Entries, port: u16| {
            let copied =
                |secret: &String| entries.held().any(|held| Some(held.port) == source && held.secret == *secret);
            let secret = info.secret.clone().filter(|secret| !copied(secret)).unwrap_or_else(|| fresh.clone());
            let held = Some(Held { port, secret: secret.clone() });
            entries.adding.insert(key.clone(), Adding { held, progress: Arc::clone(progress) });
            secret
        };
        let wait = if caller.is_none() { HANDED_ON_PORT } else { HELD_PORT };
        let (port, listener, secret) = self.take_port(own, wait, &others, progress, claim)?;
        if is_taken_by_another(folder, &self.table, LIVE_PROOF_WAIT)? {
            return Ok(Added::Taken);
        }
        if progress.abandoned.load(Ordering::Acquire) || caller.is_some_and(Caller::is_gone) {
            return Ok(Added::Dropped);
        }
        records::write_info(folder, port, &secret)?;
        // A record that cannot be written costs only the reservation.
        if !progress.abandoned.load(Ordering::Acquire)
            && let Err(error) = records::reserve_port(&self.home, &name, port)
        {
            fault::report(&format!("port record: {error}"));
        }
        Ok(Added::Listening(port, secret, listener))
    }

    /// Binds `own`, which is waited for up to `wait`, else the first free port
    /// from the first one, those kept for `others` tried last. `claim` enters
    /// the port in the table in the same hold of its lock as the port is bound.
    /// An error once the attach of `progress` is given up.
    fn take_port(
        &self,
        own: Option<u16>,
        wait: Duration,
        others: &HashSet<u16>,
        progress: &Progress,
        claim: impl Fn(&mut Entries, u16) -> String,
    ) -> io::Result<(u16, TcpListener, String)> {
        let take = |port: u16| {
            let mut entries = self.table.lock();
            if entries.held().any(|held| held.port == port) {
                return Err(io::Error::from(io::ErrorKind::AddrInUse));
            }
            let listener = open_listener(port)?;
            let secret = claim(&mut entries, port);
            Ok((port, listener, secret))
        };
        let served = |port: u16| self.table.lock().held().any(|held| held.port == port);
        if let Some(port) = own.filter(|&port| !served(port)) {
            let deadline = Instant::now() + wait;
            loop {
                match take(port) {
                    Ok(taken) => return Ok(taken),
                    Err(error) if progress.abandoned.load(Ordering::Acquire) => return Err(error),
                    // Another attach may have taken it meanwhile.
                    Err(_) if Instant::now() < deadline && !served(port) => {
                        fault::tick();
                        thread::sleep(Duration::from_millis(200));
                    }
                    Err(_) => break,
                }
            }
        }
        let last = self.first_port.saturating_add(PORT_TRIES - 1);
        let (kept, free): (Vec<u16>, Vec<u16>) = (self.first_port..=last).partition(|port| others.contains(port));
        let mut refused = io::Error::from(io::ErrorKind::AddrInUse);
        for port in free.into_iter().chain(kept) {
            match take(port) {
                Ok(taken) => return Ok(taken),
                Err(error) => refused = error,
            }
        }
        Err(refused)
    }
}

/// The refusal of an attach that met `error`. One whose `serve.json` could not
/// be read, or was written by another process meanwhile, is to be sent again.
#[track_caller]
fn refuse(what: &str, folder: &Path, error: &io::Error) -> Outcome {
    fault::report(&format!("{what} of {}: {error}", folder.display()));
    Outcome::Refused(if error.kind() == io::ErrorKind::ResourceBusy { 503 } else { 500 })
}

/// The folder at `path` as `str(Path(path).resolve())` of Python names it, None
/// when there is no folder.
pub fn resolve(path: &Path) -> Option<PathBuf> {
    fault::tick();
    let found = fs::canonicalize(path).ok().filter(|found| found.is_dir())?;
    Some(match found.to_str().and_then(|text| text.strip_prefix(r"\\?\UNC\")) {
        Some(share) => PathBuf::from(format!(r"\\{share}")),
        None => plain(found),
    })
}

/// An attach whose thread runs.
struct Attempt {
    /// The connection that waits for it; None once it is given up.
    token: Option<Token>,
    /// The vault as the client wrote it.
    vault: String,
    /// `vault` in the form two writings of one path share.
    name: OsString,
    progress: Arc<Progress>,
    started: Instant,
    thread: JoinHandle<()>,
}

impl Attempt {
    /// How long until the loop gives the attach up, zero once it is to.
    fn time_left(&self, now: Instant) -> Duration {
        let read = self.progress.time_left();
        if self.progress.checked.load(Ordering::Acquire) {
            return read;
        }
        read.min(CHECK_LIMIT.saturating_sub(now.saturating_duration_since(self.started)))
    }
}

fn name_vault(vault: &str) -> OsString {
    let path: PathBuf = Path::new(&to_os(vault)).components().collect();
    normcase(path.as_os_str())
}

/// Ends the wait of `thread` on a folder that does not answer.
#[cfg(windows)]
fn cancel_wait(thread: &JoinHandle<()>) {
    use windows_sys::Win32::System::IO::CancelSynchronousIo;

    // SAFETY: the handle is open while `thread` is held.
    unsafe { CancelSynchronousIo(thread.as_raw_handle().cast()) };
}

/// The system cannot end the wait of a thread on a folder, which lasts until
/// the folder answers.
#[cfg(not(windows))]
fn cancel_wait(_: &JoinHandle<()>) {}

/// Sends what came of an attach, with its progress, which names it.
pub type OutcomeSender = Sender<(Arc<Progress>, Outcome)>;

/// An attach that waits for its turn: the connection, the vault, and the client
/// when there is one.
type Waiting = (Token, String, Option<Arc<Caller>>);

/// The attaches the loop has to answer: those whose threads run and those that
/// wait for their turn.
pub struct Attaches {
    attacher: Arc<Attacher>,
    outcomes: OutcomeSender,
    waker: Arc<Waker>,
    queue: VecDeque<Waiting>,
    running: Vec<Attempt>,
}

impl Attaches {
    /// The outcomes of the attaches come through `outcomes`, and `waker` wakes
    /// the loop for them.
    pub fn new(attacher: Attacher, outcomes: OutcomeSender, waker: Arc<Waker>) -> Self {
        Self { attacher: Arc::new(attacher), outcomes, waker, queue: VecDeque::new(), running: Vec::new() }
    }

    /// Queues the attach of `vault` for the connection of `token`.
    pub fn push(&mut self, token: Token, vault: String, caller: Option<Arc<Caller>>) {
        self.queue.push_back((token, vault, caller));
    }

    /// Queues an attach ahead of those that wait.
    pub fn push_first(&mut self, token: Token, vault: String, caller: Option<Arc<Caller>>) {
        self.queue.push_front((token, vault, caller));
    }

    /// Drops the attach of `token` that waits for its turn, whose client has
    /// gone; whether one waited in the queue. One whose thread waits for its
    /// turn ends by itself, and answers.
    pub fn forget(&mut self, token: Token) -> bool {
        for attempt in self.running.iter().filter(|attempt| attempt.token == Some(token)) {
            attempt.progress.left.store(true, Ordering::Release);
        }
        let queued = self.queue.len();
        self.queue.retain(|(waiting, ..)| *waiting != token);
        self.queue.len() < queued
    }

    /// Drops the attach of `token`, whose project is no longer wanted: one that
    /// waits is not started, and one that runs keeps no project.
    pub fn cancel(&mut self, token: Token) {
        self.forget(token);
        for attempt in &mut self.running {
            // One that has added its project answers by itself.
            if attempt.token == Some(token) && self.attacher.table.abandon(&attempt.progress) {
                attempt.token = None;
            }
        }
    }

    /// Whether a connection waits for an attach.
    pub fn is_waiting(&self) -> bool {
        !self.queue.is_empty() || self.running.iter().any(|attempt| attempt.token.is_some())
    }

    /// Starts the queued attaches whose turn has come, and returns those to
    /// refuse, each with its status.
    pub fn start(&mut self) -> Vec<(Token, u16)> {
        let mut refused = Vec::new();
        let mut at = 0;
        while let Some((token, vault, _)) = self.queue.get(at) {
            let (token, name) = (*token, name_vault(vault));
            let mut same = self.running.iter().filter(|attempt| attempt.name == name).peekable();
            if same.peek().is_some() {
                if same.any(|attempt| attempt.token.is_some()) {
                    at += 1;
                } else {
                    // The thread of a given-up attach of this vault still runs.
                    self.queue.remove(at);
                    refused.push((token, 503));
                }
                continue;
            }
            let waited = self.running.iter().filter(|attempt| attempt.token.is_some()).count();
            let given_up = self.running.len() - waited;
            if waited + given_up.saturating_sub(MAX_GIVEN_UP) >= MAX_ATTACHES {
                break;
            }
            let Some((_, vault, caller)) = self.queue.remove(at) else {
                break;
            };
            if let Err(error) = self.spawn(token, vault, name, caller) {
                fault::report(&format!("attach: {error}"));
                refused.push((token, 500));
            }
        }
        refused
    }

    /// Attaches `vault` on a thread of its own.
    fn spawn(&mut self, token: Token, vault: String, name: OsString, caller: Option<Arc<Caller>>) -> io::Result<()> {
        let progress = Arc::new(Progress::default());
        let (attacher, outcomes, waker) = (Arc::clone(&self.attacher), self.outcomes.clone(), Arc::clone(&self.waker));
        let (written, held) = (vault.clone(), Arc::clone(&progress));
        let thread = fault::spawn(
            "attach",
            STACK,
            Box::new(move || {
                fault::follow(Arc::clone(&held));
                let folder = PathBuf::from(to_os(&written));
                let outcome =
                    fault::guard(Context::Project(folder), || attacher.attach(&written, &held, caller.as_deref()));
                let _ = outcomes.send((held, outcome.unwrap_or(Outcome::Refused(500))));
                let _ = waker.wake();
            }),
        )?;
        let token = Some(token);
        self.running.push(Attempt { token, vault, name, progress, started: Instant::now(), thread });
        Ok(())
    }

    /// Takes the end of the attach of `progress`: the connection that waits for
    /// it, if one still does, and its vault.
    pub fn finish(&mut self, progress: &Arc<Progress>) -> Option<(Option<Token>, String)> {
        let at = self.running.iter().position(|attempt| Arc::ptr_eq(&attempt.progress, progress))?;
        let attempt = self.running.swap_remove(at);
        Some((attempt.token, attempt.vault))
    }

    /// Gives up the attaches whose folders do not answer in time, and returns
    /// the connection and the vault of each.
    pub fn give_up(&mut self, now: Instant) -> Vec<(Token, String)> {
        let mut given_up = Vec::new();
        for attempt in &mut self.running {
            // One that has added its project answers by itself.
            if attempt.token.is_none() || !attempt.time_left(now).is_zero() {
                continue;
            }
            if !self.attacher.table.abandon(&attempt.progress) {
                continue;
            }
            cancel_wait(&attempt.thread);
            if let Some(token) = attempt.token.take() {
                given_up.push((token, attempt.vault.clone()));
            }
        }
        given_up
    }

    /// How long until the next attach is to be given up.
    pub fn time_left(&self, now: Instant) -> Option<Duration> {
        self.running
            .iter()
            .filter(|attempt| attempt.token.is_some() && !attempt.progress.committed.load(Ordering::Acquire))
            .map(|attempt| attempt.time_left(now))
            .min()
    }
}

/// What the routes of one project share, on both lanes.
pub struct Shared {
    /// The `.compass` folder, resolved.
    pub vault: PathBuf,
    pub port: u16,
    pub secret: String,
    /// The Compass home.
    #[allow(dead_code)]
    pub home: PathBuf,
    pub assets: Arc<Assets>,
    pub sessions: Sessions,
    pub table: Table,
}

/// What the read lane of a project keeps between its jobs, while its review
/// folder is watched. A panic loses it, and the next job begins a new one.
pub struct Memory {
    /// The review files as they were parsed, each read again once it changed.
    pub files: Project,
    pub list: WaitingList,
    pub viewers: Viewers,
    /// The names of the files of the review folder that changed since a job took
    /// them from here, and `PAGES`; an empty name says that any file may have.
    pub changed: Vec<String>,
}

/// Among the names of changed files: a file of the folder of an open page, or one
/// that a request wrote.
pub const PAGES: &str = ".";
/// The most names kept of changed files, past which any may have changed.
const MAX_CHANGED: usize = 64;

/// Adds `name` to the names of changed files, each held once.
pub fn note_change(changed: &mut Vec<String>, name: String) {
    if changed.first().is_some_and(String::is_empty) || changed.contains(&name) {
        return;
    }
    if name.is_empty() || changed.len() >= MAX_CHANGED {
        *changed = vec![String::new()];
    } else {
        changed.push(name);
    }
}

impl Memory {
    pub fn new(vault: &Path) -> Self {
        Self {
            files: Project::open(vault),
            list: WaitingList::default(),
            viewers: Viewers::default(),
            changed: vec![String::new()],
        }
    }
}

/// The most bytes of a file read at once, and held for one connection.
const PART: u64 = 256 * 1024;

/// The part of an open file that a connection is being sent.
pub struct FilePart {
    path: PathBuf,
    /// Open until its last byte is read.
    file: Option<File>,
    /// The bytes that are still to be read.
    left: u64,
    /// The bytes read and not sent.
    ready: Vec<u8>,
}

impl FilePart {
    /// The `count` bytes from byte `first` of `file`, opened from `path`. The
    /// first of them are read now, and an end of the file before the last one is
    /// an error.
    pub fn new(path: PathBuf, mut file: File, first: u64, count: u64) -> io::Result<Self> {
        fault::tick();
        file.seek(SeekFrom::Start(first))?;
        let mut part = Self { path, file: Some(file), left: count, ready: Vec::new() };
        part.read_next()?;
        Ok(part)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// How many bytes are still to be sent.
    pub fn len(&self) -> u64 {
        self.left + self.ready.len() as u64
    }

    pub fn is_read(&self) -> bool {
        self.left == 0
    }

    pub fn take_ready(&mut self) -> Vec<u8> {
        mem::take(&mut self.ready)
    }

    /// Reads the next bytes to send.
    pub fn read_next(&mut self) -> io::Result<()> {
        fault::tick();
        fault::inject::at_part(&self.path);
        let count = self.left.min(PART);
        let mut file = self.file.as_ref().ok_or(io::ErrorKind::NotFound)?.take(count);
        // The buffer is made once the file has answered, so that a file that
        // does not costs little.
        let mut first = [0; 4096];
        let read = file.read(&mut first)?;
        self.ready = Vec::with_capacity(count as usize);
        self.ready.extend_from_slice(&first[..read]);
        file.read_to_end(&mut self.ready)?;
        if self.ready.len() as u64 != count {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        self.left -= count;
        if self.left == 0 {
            self.file = None;
        }
        Ok(())
    }
}

impl Drop for FilePart {
    /// Closes the file: on this thread when it does a project's work, else on one
    /// of its own, since closing a file in a folder that does not answer can wait.
    fn drop(&mut self) {
        if let Some(file) = self.file.take()
            && !fault::is_followed()
        {
            let _ = fault::spawn("close", STACK, Box::new(move || drop(file)));
        }
    }
}

/// A request that a route is to answer for the connection of `token`.
pub struct Asked {
    pub token: Token,
    /// When it was asked.
    pub since: Instant,
    pub route: &'static Route,
    pub address: Address,
    pub request: Request,
}

/// What the worker of a project is asked to do.
pub enum Job {
    /// Reads which reviews are open. With `timer`, a timer of the project is
    /// due, and `serve.json` is looked at first for another live service.
    Reading {
        timer: bool,
    },
    Route(Box<Asked>),
    /// Runs the check of each held connection.
    Check(Vec<(Token, Box<dyn Check>)>),
    /// The client of a held connection has left.
    Leave(Box<dyn Check>),
}

/// What a job found.
pub enum Done {
    Reading(Open),
    /// Another live service has the project.
    Taken,
    Answer(Answer),
    File(Answer, FilePart),
    /// The connection is to be held, with the review folder to watch.
    Hold {
        hold: Hold,
        review: PathBuf,
    },
    /// The part with its next bytes, None when they could not be read.
    Part(Option<FilePart>),
    /// The check of each connection with what it found, None for one that
    /// panicked.
    Checked(Vec<(Token, Option<Checked>)>),
    Left,
}

pub type Checked = (Box<dyn Check>, News);

/// The end of a job of the read lane, of a post or of a read apart.
pub struct Reply {
    pub port: u16,
    /// Its number.
    pub serial: u64,
    /// What it found, None when it panicked.
    pub done: Option<Done>,
    /// What the read lane keeps. A post brings none.
    pub memory: Option<Box<Memory>>,
    /// Whether the held connections of the project are to be checked.
    pub wakes: bool,
}

pub fn next_serial() -> u64 {
    static SERIAL: AtomicU64 = AtomicU64::new(1);
    SERIAL.fetch_add(1, Ordering::Relaxed)
}

/// The job that runs, or one that could not be started or has panicked.
pub struct Running {
    serial: u64,
    progress: Arc<Progress>,
    /// The connection that waits for the job, if one still does.
    pub token: Option<Token>,
    /// Whether that connection waits for what a person looks at.
    is_page: bool,
    /// The held connections whose checks the job runs.
    pub checked: Vec<Token>,
    pub is_reading: bool,
}

/// What the worker of a project needs to run a job.
pub struct Start<'a> {
    pub project: &'a Arc<Shared>,
    /// The review folder, when it is held watched.
    pub review: Option<&'a PathBuf>,
    pub memory: &'a mut Option<Box<Memory>>,
    /// The files that changed since the last job.
    pub changed: &'a mut Vec<String>,
    pub replies: &'a Sender<Reply>,
    pub waker: &'a Arc<Waker>,
}

/// The jobs of one project, done one at a time, each on a thread that reports
/// its reads.
#[derive(Default)]
pub struct Worker {
    queue: VecDeque<Job>,
    running: Option<Running>,
    /// Whether a read of the job that runs is over its limit.
    pub unreachable: bool,
    /// How often pages were refused since the last one that came, those refused
    /// together counted once.
    pub refused: u32,
    /// When the last of them was counted.
    refused_at: Option<Instant>,
    /// Whether the process is about to end, so that no page waits long.
    pub is_ending: bool,
}

impl Worker {
    /// Adds `job`; one reading in the queue serves every wish for one.
    pub fn push(&mut self, job: Job) {
        if let Job::Reading { timer } = job
            && let Some(held) = self.queue.iter_mut().find_map(|held| match held {
                Job::Reading { timer } => Some(timer),
                _ => None,
            })
        {
            *held |= timer;
            return;
        }
        self.queue.push_back(job);
    }

    /// Takes the checks that wait in the queue.
    pub fn take_checks(&mut self) -> Vec<(Token, Box<dyn Check>)> {
        let mut taken = Vec::new();
        self.queue.retain_mut(|job| match job {
            Job::Check(checks) => {
                taken.append(checks);
                false
            }
            _ => true,
        });
        taken
    }

    /// Whether checks wait in the queue.
    pub fn has_checks(&self) -> bool {
        self.queue.iter().any(|job| matches!(job, Job::Check(_)))
    }

    /// Starts the next job when none runs. The error is a job that could not be
    /// started.
    pub fn start_next(&mut self, start: Start<'_>) -> Result<(), Running> {
        if self.running.is_some() {
            return Ok(());
        }
        let Some(job) = self.queue.pop_front() else {
            return Ok(());
        };
        let token = match &job {
            Job::Route(asked) => Some(asked.token),
            _ => None,
        };
        let is_page = matches!(&job, Job::Route(asked) if asked.route.lane == Lane::Page);
        let checked = match &job {
            Job::Check(checks) => checks.iter().map(|(token, _)| *token).collect(),
            _ => Vec::new(),
        };
        let is_reading = matches!(job, Job::Reading { .. });
        let (serial, progress) = (next_serial(), Arc::new(Progress::default()));
        let running = Running { serial, progress: Arc::clone(&progress), token, is_page, checked, is_reading };
        let desk = Desk {
            project: Arc::clone(start.project),
            review: start.review.cloned(),
            memory: start.memory.take(),
            changed: mem::take(start.changed),
        };
        let (replies, waker) = (start.replies.clone(), Arc::clone(start.waker));
        let spawned = fault::spawn(
            "project",
            STACK,
            Box::new(move || {
                fault::follow(progress);
                let port = desk.project.port;
                let context = Context::Project(desk.project.vault.clone());
                let (done, memory, wakes) = match fault::guard(context, || desk.work(job)) {
                    Some((done, memory, wakes)) => (Some(done), memory, wakes),
                    None => (None, None, false),
                };
                let _ = replies.send(Reply { port, serial, done, memory, wakes });
                let _ = waker.wake();
            }),
        );
        match spawned {
            Ok(_) => {
                self.running = Some(running);
                Ok(())
            }
            Err(error) => {
                fault::report(&format!("worker: {error}"));
                Err(running)
            }
        }
    }

    /// Takes the end of job `serial`; None for a job that does not run here.
    pub fn finish(&mut self, serial: u64) -> Option<Running> {
        if self.running.as_ref()?.serial != serial {
            return None;
        }
        self.unreachable = false;
        if self.running.as_ref().is_some_and(|running| running.is_page && running.token.is_some()) {
            (self.refused, self.refused_at) = (0, None);
        }
        self.running.take()
    }

    /// How long until a connection is to be told that the folder does not
    /// answer, zero once one is: when the running job's read is over its limit, and
    /// from then on when a request for a page has waited its limit. None when
    /// no job runs or none waits.
    pub fn time_left(&self) -> Option<Duration> {
        let running = self.running.as_ref()?;
        if !self.unreachable {
            return Some(running.progress.time_left());
        }
        let own = (running.is_page && running.token.is_some()).then(|| running.progress.read_time());
        let behind = self.queue.iter().filter_map(|job| match job {
            Job::Route(asked) => Some(asked.since.elapsed()),
            _ => None,
        });
        own.into_iter().chain(behind).max().map(|waited| self.page_limit().saturating_sub(waited))
    }

    /// Counts the refusal of a page, and tells how often pages were refused. One
    /// asked for before the last count was refused with those counted then.
    pub fn count_refusal(&mut self) -> u32 {
        if self.refused_at.is_none_or(|at| at.elapsed() >= PAGE_LIMIT) {
            self.refused = self.refused.saturating_add(1);
            self.refused_at = Some(Instant::now());
        }
        self.refused
    }

    /// How long a request for a page may wait.
    fn page_limit(&self) -> Duration {
        if self.is_ending { READ_LIMIT } else { PAGE_LIMIT }
    }

    /// Takes the connections that wait for an answer, whose requests are
    /// dropped.
    pub fn take_waiting(&mut self) -> Vec<Token> {
        self.take_tokens(|_, _| true)
    }

    /// Takes those that are to be told that a folder does not answer: every one
    /// but the requests for a page that have yet to wait their limit.
    pub fn take_refused(&mut self) -> Vec<Token> {
        let (is_slow, limit) = (self.unreachable, self.page_limit());
        self.take_tokens(|is_page, waited| !is_page || (is_slow && waited >= limit))
    }

    /// Takes the connections that `picks` picks, given whether each waits for a
    /// page and how long it has waited: the time of its own read, or since it
    /// asked while its job waits.
    fn take_tokens(&mut self, picks: impl Fn(bool, Duration) -> bool) -> Vec<Token> {
        let running = self.running.iter_mut().filter(|running| picks(running.is_page, running.progress.read_time()));
        let mut tokens: Vec<Token> = running.filter_map(|running| running.token.take()).collect();
        self.queue.retain(|job| match job {
            Job::Route(asked) if picks(asked.route.lane == Lane::Page, asked.since.elapsed()) => {
                tokens.push(asked.token);
                false
            }
            _ => true,
        });
        tokens
    }
}

/// What a job of the read lane is done with.
struct Desk {
    project: Arc<Shared>,
    review: Option<PathBuf>,
    memory: Option<Box<Memory>>,
    changed: Vec<String>,
}

impl Desk {
    fn work(mut self, job: Job) -> (Done, Option<Box<Memory>>, bool) {
        let vault = self.project.vault.clone();
        if !self.changed.is_empty() {
            self.project.sessions.take_changes(&vault.join("tmp").join("review"), &self.changed);
        }
        if let Some(memory) = &mut self.memory {
            for name in mem::take(&mut self.changed) {
                note_change(&mut memory.changed, name);
            }
            if self.review.is_none() {
                // With no watch, no change was seen.
                note_change(&mut memory.changed, String::new());
            }
        }
        match job {
            Job::Reading { timer } => (self.read_open(timer), self.memory, false),
            Job::Route(asked) => {
                let mut memory = self.memory.unwrap_or_else(|| Box::new(Memory::new(&vault)));
                let (done, wakes) = run_route(*asked, &self.project, &mut memory, self.review);
                (done, Some(memory), wakes)
            }
            Job::Check(checks) => {
                let mut memory = self.memory.unwrap_or_else(|| Box::new(Memory::new(&vault)));
                let mut wakes = false;
                let checked = checks.into_iter().map(|(token, mut check)| {
                    let context = Context::Project(vault.clone());
                    let found = fault::guard(context, || {
                        let mut ground = Ground { project: &self.project, memory: &mut memory, wakes: false };
                        let news = check.check(&mut ground);
                        wakes |= ground.wakes;
                        (check, news)
                    });
                    if found.is_none() {
                        // What a panic left half read is not kept.
                        *memory = Memory::new(&vault);
                    }
                    (token, found)
                });
                let checked = checked.collect();
                (Done::Checked(checked), Some(memory), wakes)
            }
            Job::Leave(mut check) => {
                let mut memory = self.memory.unwrap_or_else(|| Box::new(Memory::new(&vault)));
                let mut ground = Ground { project: &self.project, memory: &mut memory, wakes: false };
                check.leave(&mut ground);
                let wakes = ground.wakes;
                (Done::Left, Some(memory), wakes)
            }
        }
    }

    fn read_open(&self, timer: bool) -> Done {
        // A service that is slow to answer, or a file that cannot be read, is
        // looked at again at the next timer.
        if timer && matches!(is_taken_by_another(&self.project.vault, &self.project.table, PROOF_WAIT), Ok(true)) {
            return Done::Taken;
        }
        let Some((reviews, last_aged)) = self.list_open() else {
            return Done::Reading(Open::Unread);
        };
        // A review whose request cannot be read is among them.
        self.project.sessions.retain(|id| reviews.iter().any(|(open, _)| open == id));
        Done::Reading(Open::of(&reviews, last_aged))
    }

    /// The reviews that are not over; None when the project folder is not there or
    /// its reviews cannot be listed.
    fn list_open(&self) -> Option<OpenReviews> {
        let mut files = Project::open(&self.project.vault);
        let found = files.list_open().ok()?;
        if !found.0.is_empty() {
            return Some(found);
        }
        // A folder that was away during the reading may be back.
        fault::tick();
        if self.project.vault.is_dir() { files.list_open().ok() } else { None }
    }
}

/// Runs the route of `asked`; what it gives, and whether the held connections
/// are to be checked. `review` is the review folder, when it is held watched.
pub fn run_route(asked: Asked, project: &Arc<Shared>, memory: &mut Memory, review: Option<PathBuf>) -> (Done, bool) {
    // The first read of a route is timed though it reports none.
    fault::tick();
    let Asked { route, address, request, .. } = asked;
    fault::inject::at_page(&address.id, &project.table);
    let mut call = Call { ground: Ground { project, memory, wakes: false }, request, address };
    let given = (route.run)(&mut call);
    let wakes = call.ground.wakes;
    let done = match given {
        Err(answer) | Ok(Served::Answer(answer)) => Done::Answer(answer),
        Ok(Served::File(answer, part)) => Done::File(answer, part),
        Ok(Served::Hold(hold)) => {
            let folder = || Resolver::default().real(&project.vault.join("tmp").join("review"));
            Done::Hold { hold, review: review.unwrap_or_else(folder) }
        }
    };
    (done, wakes)
}

/// A socket listening on `port` of 127.0.0.1 that shares it with no other
/// program and does not block.
#[cfg(windows)]
pub fn open_listener(port: u16) -> io::Result<TcpListener> {
    use std::mem::{size_of, zeroed};
    use std::net::Ipv4Addr;
    use std::os::windows::io::{FromRawSocket, RawSocket};
    use std::ptr::null;
    use std::sync::Once;

    use windows_sys::Win32::Networking::WinSock::{
        AF_INET, IN_ADDR, IN_ADDR_0, INVALID_SOCKET, IPPROTO_TCP, SO_EXCLUSIVEADDRUSE, SOCK_STREAM, SOCKADDR,
        SOCKADDR_IN, SOL_SOCKET, SOMAXCONN, WSA_FLAG_NO_HANDLE_INHERIT, WSA_FLAG_OVERLAPPED, WSADATA, WSAGetLastError,
        WSASocketW, WSAStartup, bind, listen, setsockopt,
    };

    static STARTUP: Once = Once::new();
    // SAFETY: `data` is a plain structure that `WSAStartup` fills.
    STARTUP.call_once(|| unsafe {
        let mut data: WSADATA = zeroed();
        WSAStartup(0x0202, &mut data);
    });
    // SAFETY: the call takes no pointer but the null of a protocol record.
    let socket = unsafe {
        WSASocketW(
            i32::from(AF_INET),
            SOCK_STREAM,
            IPPROTO_TCP,
            null(),
            0,
            WSA_FLAG_OVERLAPPED | WSA_FLAG_NO_HANDLE_INHERIT,
        )
    };
    // SAFETY: the error of the call just made.
    let failed = || io::Error::from_raw_os_error(unsafe { WSAGetLastError() });
    if socket == INVALID_SOCKET {
        return Err(failed());
    }
    // SAFETY: `socket` is open and owned by nothing else; the listener closes it.
    let listener = unsafe { TcpListener::from_raw_socket(socket as RawSocket) };
    let exclusive = 1_i32;
    let address = SOCKADDR_IN {
        sin_family: AF_INET,
        sin_port: port.to_be(),
        sin_addr: IN_ADDR { S_un: IN_ADDR_0 { S_addr: u32::from(Ipv4Addr::LOCALHOST).to_be() } },
        sin_zero: [0; 8],
    };
    // SAFETY: each pointer names a local of the length passed with it.
    let done = unsafe {
        setsockopt(socket, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, (&raw const exclusive).cast(), size_of::<i32>() as i32) == 0
            && bind(socket, (&raw const address).cast::<SOCKADDR>(), size_of::<SOCKADDR_IN>() as i32) == 0
            && listen(socket, SOMAXCONN as i32) == 0
    };
    if !done {
        return Err(failed());
    }
    listener.set_nonblocking(true)?;
    Ok(listener)
}

/// A socket listening on `port` of 127.0.0.1 that shares it with no other
/// program and does not block. The standard library sets `SO_REUSEADDR`, which
/// lets a port be taken again while its closed connections linger.
#[cfg(not(windows))]
pub fn open_listener(port: u16) -> io::Result<TcpListener> {
    let listener = TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, port))?;
    listener.set_nonblocking(true)?;
    Ok(listener)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::routes::{Access, Body, Lane, Shape};

    #[test]
    fn the_names_of_changed_files_are_held_once_and_give_way_to_any() {
        let mut changed = Vec::new();
        for name in ["a", "b", "a"] {
            note_change(&mut changed, name.to_string());
        }
        assert_eq!(changed, ["a", "b"]);
        for number in 0..MAX_CHANGED {
            note_change(&mut changed, number.to_string());
        }
        assert_eq!(changed, [""]);
        note_change(&mut changed, "c".to_string());
        assert_eq!(changed, [""]);
    }

    fn make_project(folder: &Path) -> Arc<Shared> {
        Arc::new(Shared {
            vault: folder.to_path_buf(),
            port: 1,
            secret: String::new(),
            home: folder.to_path_buf(),
            assets: Arc::new(Assets::new(folder)),
            sessions: Sessions::default(),
            table: Table::default(),
        })
    }

    #[test]
    fn a_route_that_reports_no_read_is_timed_from_its_start() {
        const ROW: Route = Route {
            method: "GET",
            shape: Shape::Static,
            access: Access::Anyone,
            lane: Lane::Read,
            body: Body::None,
            run: |_| {
                thread::sleep(Duration::from_millis(30));
                Ok(Served::Answer(Answer::refusal(200)))
            },
        };
        let folder = std::env::temp_dir();
        let project = make_project(&folder);
        let (progress, mut memory) = (Arc::new(Progress::default()), Memory::new(&folder));
        fault::follow(Arc::clone(&progress));
        let asked = Asked {
            token: Token(9),
            since: Instant::now(),
            route: &ROW,
            address: Address::default(),
            request: Request::default(),
        };
        run_route(asked, &project, &mut memory, Some(folder));
        assert!(progress.read_time() >= Duration::from_millis(20), "{:?}", progress.read_time());
    }

    #[test]
    fn pages_refused_together_are_counted_once() {
        let mut worker = Worker::default();
        assert_eq!([worker.count_refusal(), worker.count_refusal(), worker.count_refusal()], [1, 1, 1]);
        worker.refused_at = Instant::now().checked_sub(PAGE_LIMIT);
        assert_eq!([worker.count_refusal(), worker.count_refusal()], [2, 2]);
    }

    #[test]
    fn the_memory_goes_from_job_to_job_until_one_panics() {
        fn remember(call: &mut Call<'_>) -> Result<Served, Answer> {
            let seen = call.ground.memory.changed.join(",");
            call.ground.memory.changed = vec![call.address.rest.clone()];
            if call.address.rest == "panic" {
                panic!("asked for");
            }
            Ok(Served::Answer(Answer::json(seen)))
        }
        const ROW: Route = Route {
            method: "GET",
            shape: Shape::Static,
            access: Access::Anyone,
            lane: Lane::Read,
            body: Body::None,
            run: remember,
        };
        let folder = std::env::temp_dir();
        let project = make_project(&folder);
        let poll = mio::Poll::new().unwrap();
        let waker = Arc::new(Waker::new(poll.registry(), Token(0)).unwrap());
        let (sender, replies) = crate::queue::channel();
        let (mut worker, mut memory, mut changed) = (Worker::default(), None, Vec::new());
        let mut ask = |rest: &str, name: &str| {
            let address = Address { rest: rest.to_string(), ..Address::default() };
            worker.push(Job::Route(Box::new(Asked {
                token: Token(9),
                since: Instant::now(),
                route: &ROW,
                address,
                request: Request::default(),
            })));
            changed.push(name.to_string());
            let start = Start {
                project: &project,
                review: Some(&folder),
                memory: &mut memory,
                changed: &mut changed,
                replies: &sender,
                waker: &waker,
            };
            assert!(worker.start_next(start).is_ok());
            let reply = replies.iter().next().unwrap();
            assert_eq!(worker.finish(reply.serial).and_then(|ended| ended.token), Some(Token(9)));
            memory = reply.memory;
            match reply.done {
                Some(Done::Answer(answer)) => String::from_utf8(answer.body).unwrap(),
                _ => "lost".to_string(),
            }
        };
        assert_eq!(ask("one", "a.json"), "");
        assert_eq!(ask("two", "b.json"), "one,b.json");
        assert_eq!(ask("panic", "c.json"), "lost");
        // A new memory has seen no file.
        assert_eq!(ask("three", "d.json"), "");
    }

    #[test]
    fn a_file_that_ends_before_its_last_byte_is_an_error() {
        let path = std::env::temp_dir().join(format!("compass-part-{}", std::process::id()));
        fs::write(&path, vec![7; PART as usize + 5]).unwrap();
        let open = |first, count| FilePart::new(path.clone(), File::open(&path).unwrap(), first, count);
        let mut part = open(1, PART + 4).unwrap();
        assert_eq!((part.len(), part.is_read(), part.take_ready().len() as u64), (PART + 4, false, PART));
        part.read_next().unwrap();
        assert_eq!((part.len(), part.is_read(), part.take_ready()), (4, true, vec![7; 4]));
        let mut short = open(1, PART + 5).unwrap();
        assert!(short.read_next().is_err() && open(PART, 6).is_err());
        fs::remove_file(&path).unwrap();
    }
}
