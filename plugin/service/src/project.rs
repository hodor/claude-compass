//! The projects the service serves, each with a port and a secret of its own.
//! Every read of a project's files runs away from the server loop: each attach
//! on a thread, and the reading of an attached project by its worker, one job
//! at a time. Each thread reports its reads, so the loop tells a folder that
//! does not answer and goes on without it. No handle on a project's folder is
//! kept.

use std::collections::{HashMap, HashSet, VecDeque};
use std::ffi::OsString;
use std::fs;
use std::io;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::pypath::{Resolver, plain};
use crate::pyvalue::{from_os, to_os};
use crate::timers::Open;
use crate::waiting::{NoPage, Project};
use crate::{proof, records};

/// The ports searched from the first one, as `PORT_TRIES` of `reviewserve.py`.
const PORT_TRIES: u16 = 200;
/// How long an attach waits for its project's own port, which the closing
/// connections of a service before it can hold for a moment.
const HELD_PORT: Duration = Duration::from_secs(2);
/// The longest an attach may take to learn that its folder answers.
const CHECK_LIMIT: Duration = Duration::from_secs(2);
/// The stack of a thread that reads a project's files.
pub const STACK: usize = 512 * 1024;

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
    /// The projects an attach is at work on, each with the port and the secret
    /// it is to be served with once they are chosen.
    adding: HashMap<OsString, Option<Held>>,
}

impl Entries {
    /// The projects that hold a port and a secret.
    fn held(&self) -> impl Iterator<Item = &Held> {
        self.served.values().chain(self.adding.values().flatten())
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
    /// The status to refuse with.
    Refused(u16),
}

pub struct Attacher {
    /// The Compass home.
    pub home: PathBuf,
    /// The first port a project can be given.
    pub first_port: u16,
    pub table: Table,
}

impl Attacher {
    /// Adds the project whose `.compass` folder is `vault`, a held string.
    pub fn attach(&self, vault: &str, progress: &Progress) -> Outcome {
        let written = PathBuf::from(to_os(vault));
        let Some(folder) = written.is_absolute().then(|| resolve(&written)).flatten() else {
            progress.checked.store(true, Ordering::Release);
            return Outcome::Refused(404);
        };
        let key = Resolver::default().key(&folder);
        {
            let mut entries = self.table.lock();
            // An attach that was given up can still be at work on the project.
            if entries.adding.contains_key(&key) {
                return Outcome::Refused(503);
            }
            entries.adding.insert(key.clone(), None);
        }
        let _claim = Claim { table: &self.table, key: &key };
        let known = self.table.lock().served.get(&key).map(|held| (held.port, held.secret.clone()));
        if let Some((port, secret)) = known {
            let info = records::read_info(&folder);
            progress.checked.store(true, Ordering::Release);
            // A `serve.json` that is gone or names anything else is written again.
            if !info.names(port, &secret)
                && let Err(error) = records::write_info(&folder, port, &secret)
            {
                return refuse("serve.json", &folder, &error);
            }
            return Outcome::Known(key.clone());
        }
        match self.add(&folder, &key, progress) {
            Ok(Some((port, secret, listener))) => {
                let mut entries = self.table.lock();
                if progress.abandoned.load(Ordering::Acquire) {
                    return Outcome::Refused(503);
                }
                progress.committed.store(true, Ordering::Release);
                entries.served.insert(key.clone(), Held { port, secret: secret.clone() });
                Outcome::Attached(Attached { key: key.clone(), vault: folder, port, secret, listener })
            }
            Ok(None) => Outcome::Refused(503),
            Err(error) => refuse("attach", &folder, &error),
        }
    }

    /// Binds the port of the project at `folder` and writes its `serve.json`
    /// and its entry of the port record. An attach that was given up writes
    /// neither, and is None.
    fn add(
        &self,
        folder: &Path,
        key: &OsString,
        progress: &Progress,
    ) -> io::Result<Option<(u16, String, TcpListener)>> {
        let info = records::read_info(folder);
        progress.checked.store(true, Ordering::Release);
        let name = from_os(folder.as_os_str());
        let kept = records::kept_ports(&self.home);
        let own = info.port.or_else(|| kept.iter().find(|(vault, _)| *vault == name).map(|&(_, port)| port));
        let others: HashSet<u16> = kept.iter().filter(|(vault, _)| *vault != name).map(|&(_, port)| port).collect();
        let (port, listener) = self.take_port(own, &others)?;
        let fresh = proof::new_secret()?;
        let secret = {
            let mut entries = self.table.lock();
            // A copied project folder brings the `serve.json` of its source, which
            // names the port and the secret the source is served with. The copy is
            // given a secret of its own.
            let source = info.port;
            let copied =
                |secret: &String| entries.held().any(|held| Some(held.port) == source && held.secret == *secret);
            let secret = info.secret.filter(|secret| !copied(secret)).unwrap_or(fresh);
            entries.adding.insert(key.clone(), Some(Held { port, secret: secret.clone() }));
            secret
        };
        if progress.abandoned.load(Ordering::Acquire) {
            return Ok(None);
        }
        records::write_info(folder, port, &secret)?;
        // A record that cannot be written costs only the reservation.
        if !progress.abandoned.load(Ordering::Acquire)
            && let Err(error) = records::reserve_port(&self.home, &name, port)
        {
            fault::report(&format!("port record: {error}"));
        }
        Ok(Some((port, secret, listener)))
    }

    /// `own`, else the first free port from the first one, those kept for
    /// `others` tried last.
    fn take_port(&self, own: Option<u16>, others: &HashSet<u16>) -> io::Result<(u16, TcpListener)> {
        let served = |port: u16| self.table.lock().held().any(|held| held.port == port);
        if let Some(port) = own.filter(|&port| !served(port)) {
            let deadline = Instant::now() + HELD_PORT;
            loop {
                match open_listener(port) {
                    Ok(listener) => return Ok((port, listener)),
                    Err(_) if Instant::now() < deadline => {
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
            match open_listener(port) {
                Ok(listener) => return Ok((port, listener)),
                Err(error) => refused = error,
            }
        }
        Err(refused)
    }
}

#[track_caller]
fn refuse(what: &str, folder: &Path, error: &io::Error) -> Outcome {
    fault::report(&format!("{what} of {}: {error}", folder.display()));
    Outcome::Refused(500)
}

/// The folder at `path` as `str(Path(path).resolve())` of Python names it, None
/// when there is no folder.
fn resolve(path: &Path) -> Option<PathBuf> {
    fault::tick();
    let found = fs::canonicalize(path).ok().filter(|found| found.is_dir())?;
    Some(match found.to_str().and_then(|text| text.strip_prefix(r"\\?\UNC\")) {
        Some(share) => PathBuf::from(format!(r"\\{share}")),
        None => plain(found),
    })
}

/// An attach that the loop waits for.
pub struct Attempt {
    /// The vault as the client wrote it.
    pub vault: String,
    pub progress: Arc<Progress>,
    pub started: Instant,
}

impl Attempt {
    /// How long until the loop gives the attach up, zero once it is to.
    pub fn time_left(&self, now: Instant) -> Duration {
        let read = self.progress.time_left();
        if self.progress.checked.load(Ordering::Acquire) {
            return read;
        }
        read.min(CHECK_LIMIT.saturating_sub(now.saturating_duration_since(self.started)))
    }
}

/// Sends the token of an attach, its progress, which tells it from a later one
/// of the same connection, and what came of it.
pub type OutcomeSender = Sender<(Token, Arc<Progress>, Outcome)>;

/// Attaches `vault` on a thread of its own: the outcome comes back through
/// `outcomes` with `token`, and `waker` wakes the loop.
pub fn start_attach(
    attacher: &Arc<Attacher>,
    token: Token,
    vault: String,
    outcomes: &OutcomeSender,
    waker: &Arc<Waker>,
) -> io::Result<Attempt> {
    let progress = Arc::new(Progress::default());
    let attempt = Attempt { vault: vault.clone(), progress: Arc::clone(&progress), started: Instant::now() };
    let (attacher, outcomes, waker) = (Arc::clone(attacher), outcomes.clone(), Arc::clone(waker));
    thread::Builder::new().name("attach".into()).stack_size(STACK).spawn(move || {
        fault::follow(Arc::clone(&progress));
        let folder = PathBuf::from(to_os(&vault));
        let outcome = fault::guard(Context::Project(folder), || attacher.attach(&vault, &progress));
        let _ = outcomes.send((token, progress, outcome.unwrap_or(Outcome::Refused(500))));
        let _ = waker.wake();
    })?;
    Ok(attempt)
}

/// What the worker of a project is asked to do.
pub enum Job {
    /// Reads which reviews are open.
    Reading,
    /// Takes the page request of `token` for the review `id`: its event stream
    /// with the place of its document, else its live request.
    Page { token: Token, id: String, position: Option<String> },
}

/// What a job found.
pub enum Done {
    Reading(Open),
    /// The review folder to watch and the folder of the page's document, or
    /// the status to refuse with.
    Page {
        found: Result<(PathBuf, Option<PathBuf>), u16>,
        is_stream: bool,
    },
}

/// A job's answer: the port of its project, its number, and what it found,
/// None when it panicked.
pub type Reply = (u16, u64, Option<Done>);

/// The job that runs.
struct Running {
    serial: u64,
    progress: Arc<Progress>,
    /// The connection that waits for the job, if one still does.
    token: Option<Token>,
    is_page: bool,
}

/// What the worker of a project needs to run a job.
pub struct Start<'a> {
    pub vault: &'a Path,
    /// The review folder, when it is held watched.
    pub review: Option<&'a PathBuf>,
    pub port: u16,
    pub table: &'a Table,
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
}

impl Worker {
    /// Adds `job`; one reading in the queue serves every wish for one.
    pub fn push(&mut self, job: Job) {
        if !matches!(job, Job::Reading) || !self.queue.iter().any(|held| matches!(held, Job::Reading)) {
            self.queue.push_back(job);
        }
    }

    /// Starts the next job when none runs. The error is the connection that
    /// waited for a job that could not be started.
    pub fn start_next(&mut self, start: &Start<'_>) -> Result<(), Option<Token>> {
        static SERIAL: AtomicU64 = AtomicU64::new(1);
        if self.running.is_some() {
            return Ok(());
        }
        let Some(job) = self.queue.pop_front() else {
            return Ok(());
        };
        let (token, is_page) = match &job {
            Job::Reading => (None, false),
            Job::Page { token, .. } => (Some(*token), true),
        };
        let serial = SERIAL.fetch_add(1, Ordering::Relaxed);
        let progress = Arc::new(Progress::default());
        let (vault, review, port) = (start.vault.to_path_buf(), start.review.cloned(), start.port);
        let (table, replies, waker) = (start.table.clone(), start.replies.clone(), Arc::clone(start.waker));
        let held = Arc::clone(&progress);
        let spawned = thread::Builder::new().name("project".into()).stack_size(STACK).spawn(move || {
            fault::follow(held);
            let done = fault::guard(Context::Project(vault.clone()), || do_job(job, &vault, review, &table));
            let _ = replies.send((port, serial, done));
            let _ = waker.wake();
        });
        match spawned {
            Ok(_) => {
                self.running = Some(Running { serial, progress, token, is_page });
                Ok(())
            }
            Err(error) => {
                fault::report(&format!("worker: {error}"));
                Err(token)
            }
        }
    }

    /// Takes the end of job `serial`: the connection that still waits for it,
    /// and whether it was a page's. None for a job that does not run here.
    pub fn finish(&mut self, serial: u64) -> Option<(Option<Token>, bool)> {
        if self.running.as_ref()?.serial != serial {
            return None;
        }
        self.unreachable = false;
        self.running.take().map(|running| (running.token, running.is_page))
    }

    /// How long until the running job's read is over its limit, zero once it
    /// is; None when no job runs or it is over already.
    pub fn time_left(&self) -> Option<Duration> {
        let running = self.running.as_ref().filter(|_| !self.unreachable)?;
        Some(running.progress.time_left())
    }

    /// Takes the connections that wait for a page, whose requests are dropped.
    pub fn take_waiting(&mut self) -> Vec<Token> {
        let mut tokens: Vec<Token> = self.running.iter_mut().filter_map(|running| running.token.take()).collect();
        self.queue.retain(|job| match job {
            Job::Page { token, .. } => {
                tokens.push(*token);
                false
            }
            Job::Reading => true,
        });
        tokens
    }
}

/// Does `job` for the project at `vault`, whose review folder is `review` when
/// it is held watched.
fn do_job(job: Job, vault: &Path, review: Option<PathBuf>, table: &Table) -> Done {
    match job {
        Job::Reading => {
            let (reviews, last_aged) = Project::open(vault).list_open();
            Done::Reading(Open::of(&reviews, last_aged))
        }
        Job::Page { id, position, .. } => {
            fault::inject::at_page(&id, table);
            let is_stream = position.is_some();
            let folder = match position {
                None => Ok(None),
                Some(position) => Project::open(vault).open_page(&id, &position).map_err(|refused| match refused {
                    NoPage::Over => 410,
                    NoPage::NotANumber => 400,
                    NoPage::Unknown | NoPage::NotListed => 404,
                }),
            };
            let found = folder.map(|folder| {
                let review = review.unwrap_or_else(|| Resolver::default().real(&vault.join("tmp").join("review")));
                (review, folder)
            });
            Done::Page { found, is_stream }
        }
    }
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
