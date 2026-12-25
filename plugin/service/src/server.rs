//! The HTTP server: one loop on `mio` for every socket, which sleeps until a
//! socket, a thread or a timer has something for it. The main port takes
//! `/attach` and the routes of `home`, and each attached project is served on a
//! port of its own, with a secret of its own. The loop opens no file of a
//! project: each attach runs on a thread of its own, and each project's files
//! are read by its worker, a thread of a post, of `apart` or of `home`, so that a
//! slow or faulty project holds up no other. A project whose read is over its
//! limit is not reachable until the read ends, and its requests that need its
//! files are answered 503. What a person looks at is on the lane `Page`: such a
//! request waits up to `PAGE_LIMIT` in the queue of its project's worker, which
//! takes no thread and no place of another project, and a page that is refused
//! then loads itself again (`reload`). An attach over its limit is given up.
//!
//! A request is checked once its head has arrived, by `routes` on the port of a
//! project, and its body is kept only when it is to be read. A refusal on the
//! port of a project is `{"error": "<words>"}`. A file is sent in parts, each
//! read by a thread of its own (`apart`) once the client has taken the one before.
//!
//! A page is a connection held open, which its check gives something to send.
//! While a project has one, its review folder is watched, and so is the folder
//! of each page's document, and a change there runs the checks. The review folder
//! stays watched for the watch time after the last page left, and what the worker
//! keeps in memory lasts as long. A project is released by `/stop` on its port, and when its release
//! time passes with no page and no open review. Once a proved attach or a
//! request with the page token has arrived, the process ends as soon as it
//! serves no project, no attach waits, no post is at work and `home` does not hold
//! it.
//!
//! A project whose `serve.json` names another live service is left to it: an
//! attach of it is answered 409, and its release or age timer releases it.
//! `/handover` on the main port ends the process for a successor: it takes no
//! further attach, waits for the answers it is making, names its projects in the
//! machine record, and releases them all. A post that has begun to write by then
//! keeps the process until it is answered; any other is given up and stores
//! nothing. The service that starts next attaches each project the record names.
//! The record names the projects a service serves and those it has yet to attach;
//! the latter keep the process, for at most the release time while no project is
//! attached.

use std::collections::{HashMap, HashSet};
use std::env;
use std::ffi::OsString;
use std::io::{self, Read, Write};
use std::mem;
use std::net::Shutdown;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use mio::net::{TcpListener, TcpStream};
use mio::{Events, Interest, Poll, Token, Waker};

use crate::apart::{Apart, For};
use crate::assets::Assets;
use crate::fault::{self, Context, Progress, READ_LIMIT};
use crate::home::{self, Act, Home, Take};
use crate::http::{Head, Parsed, Request, parse_head, write_head, write_stream_head};
use crate::order;
use crate::pending::Pending;
use crate::posts::Posts;
use crate::project::{
    Asked, Attached, Attacher, Attaches, Caller, Checked, Done, FilePart, Job, Memory, Outcome, PAGE_LIMIT, PAGES,
    Reply, Running, Shared, Start, Table, Worker, note_change, open_listener,
};
use crate::proof::{self, Challenges};
use crate::pypath::normcase;
use crate::pyvalue::{self, Value, from_os, to_os};
use crate::queue::{Receiver, Sender, channel};
use crate::routes::{self, Access, Address, Check, Hold, Lane, Route};
use crate::session::Sessions;
use crate::timers::{Clock, Times};
use crate::watch::{Folders, Told};
use crate::{records, reload};

/// The token of the main port's listener.
const MAIN: Token = Token(0);
/// The token by which a thread wakes the loop.
const WAKE: Token = Token(1);
/// Reads and requests one connection is served before the others get a turn.
const TURN: u32 = 32;
/// The most bytes read from a socket at once.
const CHUNK: usize = 16 * 1024;
const ACCEPT_RETRY: Duration = Duration::from_secs(1);
/// How long an ending process waits for its answers to be read.
const END_WAIT: Duration = Duration::from_secs(1);
/// The longest a handover waits for the answers being made, below the time a
/// client gives the process to end.
const HANDOVER_WAIT: Duration = Duration::from_secs(4);
/// The longest a change to the projects waits for the attaches under way, so
/// that a burst of them is one write of the machine record.
const RECORD_WAIT: Duration = Duration::from_millis(100);
/// The longest a connection may take to send a whole request.
const REQUEST_WAIT: Duration = Duration::from_secs(30);
/// The longest a client may leave what it was sent untaken.
const TAKE_WAIT: Duration = Duration::from_secs(300);
/// How long the folder of a page rests before its changes are told, and the
/// longest they are gathered.
const REST: Duration = Duration::from_millis(20);
const GATHER: Duration = Duration::from_millis(500);
/// The largest body of a `/stop` or a `/handover`, of an `/attach`, and of
/// another request to the main port.
const STOP_BODY: u64 = 4096;
const ATTACH_BODY: u64 = 64 * 1024;
const MAIN_BODY: u64 = 1024 * 1024;
/// The most checks one job of a worker runs, so that the project's other
/// requests get their turn.
const CHECKS: usize = 16;
/// The most of them that are of the reviews that changed last, while others wait.
const FIRST_CHECKS: usize = 12;
/// The most reviews whose checks come first.
const FIRST_REVIEWS: usize = 8;
/// The most bytes kept of what a connection sends while its answer is made.
const AHEAD: usize = 128 * 1024;
/// The most bytes a held connection may have yet to take and still be sent more.
const BEHIND: usize = 64 * 1024;

pub struct Options {
    /// The Compass home.
    pub home: PathBuf,
    /// The main port.
    pub port: u16,
    /// The first port a project can be given.
    pub first_port: u16,
    pub times: Times,
    pub stamp: crate::Stamp,
}

struct Listener {
    port: u16,
    socket: TcpListener,
}

/// An attached project, as the loop knows it.
struct Served {
    key: OsString,
    shared: Arc<Shared>,
    /// The review folder, while it is held watched.
    review: Option<PathBuf>,
    /// What the worker keeps, while no job has it.
    memory: Option<Box<Memory>>,
    /// The files of the review folder that changed since a job was told, and
    /// `PAGES`.
    changed: Vec<String>,
    /// The reviews that changed last, whose checks come first.
    first: Vec<String>,
    clock: Clock,
    worker: Worker,
}

/// What an open page holds beside its connection.
#[derive(Default)]
struct Page {
    /// The watched folder of its document, if one is.
    folder: Option<PathBuf>,
    /// Its check; None while a job runs it, and for a main page.
    check: Option<Box<dyn Check>>,
    /// Whether the check is to run.
    wanted: bool,
    /// When the check is to run though nothing changed.
    again: Option<Instant>,
    /// The number of the job its check ran in last, by which the pages take
    /// turns.
    turn: u64,
}

/// Who answers a request.
enum Target {
    /// The routes of the main port.
    Main,
    Ping,
    Stop,
    Route(&'static Route, Address),
}

/// A request that passed its checks and whose body has yet to arrive whole.
struct Taking {
    request: Request,
    target: Target,
    length: usize,
}

/// The changes of a page's folder that are not told yet.
struct Gathered {
    since: Instant,
    last: Instant,
}

impl Gathered {
    fn due(&self) -> Instant {
        (self.last + REST).min(self.since + GATHER)
    }
}

/// Gives the freed memory that the heaps of the process hold for later requests
/// back to the system. It takes some 0.1 ms.
#[cfg(windows)]
pub fn give_back_memory() {
    use std::ptr::null_mut;

    use windows_sys::Win32::System::Memory::{HeapOptimizeResources, HeapSetInformation};
    use windows_sys::Win32::System::SystemServices::HEAP_OPTIMIZE_RESOURCES_CURRENT_VERSION;

    // `HEAP_OPTIMIZE_RESOURCES_INFORMATION`: its version, and no flags.
    let what = [HEAP_OPTIMIZE_RESOURCES_CURRENT_VERSION, 0];
    // SAFETY: no heap named means every heap, and `what` is read for its own size.
    unsafe { HeapSetInformation(null_mut(), HeapOptimizeResources, (&raw const what).cast(), size_of_val(&what)) };
}

#[cfg(not(windows))]
pub fn give_back_memory() {}

impl Served {
    /// Lets go what the worker keeps while the review folder is watched, and
    /// returns that folder, when it was.
    fn end_watch(&mut self) -> Option<PathBuf> {
        if self.memory.take().is_some() {
            give_back_memory();
        }
        self.changed = Vec::new();
        self.review.take()
    }
}

struct Connection {
    stream: TcpStream,
    /// The port that accepted it.
    port: u16,
    input: Vec<u8>,
    output: Vec<u8>,
    sent: usize,
    /// The connection closes once `output` is sent and nothing is waited for.
    close_after: bool,
    /// The request was refused unread: the rest of it is read and dropped, so
    /// that closing does not reset the connection before the answer arrives.
    refused: bool,
    /// The request whose body is being taken into `input`.
    taking: Option<Taking>,
    /// The file being sent, once a part of it was: what is still to be read of
    /// it, None while a thread has it or once it is read whole.
    file: Option<FilePart>,
    is_sending_file: bool,
    /// Its last request is one a browser shows the answer of.
    navigates: bool,
    /// A thread is making the answer, and no further request is read.
    waiting: bool,
    /// The client stopped sending while its answer was made.
    ended: bool,
    /// The client as the thread of its attach sees it.
    caller: Option<Arc<Caller>>,
    /// The page the connection is held open for. It takes no further request,
    /// and lasts until the client leaves or the project is released.
    page: Option<Page>,
    /// When the connection is closed, for a request that is not yet whole or an
    /// answer that its client does not take.
    due: Option<Instant>,
    interest: Interest,
}

/// When a client that has yet to take bytes is given up: `TAKE_WAIT` after it
/// last took one.
fn give_up_at(due: Option<Instant>, took: bool, now: Instant) -> Instant {
    due.filter(|_| !took).unwrap_or(now + TAKE_WAIT)
}

/// Whether a socket with this error is as good as before.
fn is_passing(error: &io::Error) -> bool {
    matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted)
}

/// Whether the projects are handed on at `now`: once no answer is being made, and
/// at the time `by` whatever is.
fn is_to_hand_over(by: Instant, now: Instant, is_answering: bool) -> bool {
    by <= now || !is_answering
}

impl Connection {
    fn has_unsent(&self) -> bool {
        self.sent < self.output.len()
    }

    /// Writes `answer`. A client that asked with `HEAD` gets no body.
    fn write_answer(&mut self, answer: &Answer, is_head: bool, keep_alive: bool) {
        let body = if is_head { &[][..] } else { &answer.body[..] };
        self.write_head(answer, body.len() as u64, keep_alive);
        self.output.extend_from_slice(body);
    }

    fn write_head(&mut self, answer: &Answer, length: u64, keep_alive: bool) {
        let Answer { status, kind, cache, headers, .. } = answer;
        write_head(&mut self.output, &Head { status: *status, kind, cache, headers, length, keep_alive });
    }

    /// Writes `answer` to the request that is not to be read, and closes the
    /// connection once the client has sent the rest of it.
    fn refuse(&mut self, answer: &Answer, is_head: bool) {
        self.write_answer(answer, is_head, false);
        self.input = Vec::new();
        self.taking = None;
        self.close_after = true;
        self.refused = true;
        self.due = Some(Instant::now() + REQUEST_WAIT);
    }

    /// Takes into `input` the first bytes the socket holds unread.
    fn read_arrived(&mut self) {
        let mut chunk = [0u8; CHUNK];
        if let Ok(read) = self.stream.read(&mut chunk) {
            self.input.extend_from_slice(&chunk[..read]);
        }
    }
}

#[derive(Clone)]
pub struct Answer {
    pub status: u16,
    pub kind: &'static str,
    /// The value of `Cache-Control`.
    pub cache: &'static str,
    /// Header lines beside those of every answer, each with its CRLF.
    pub headers: String,
    pub body: Vec<u8>,
    /// The project of the port is released once the answer is made.
    pub release: bool,
}

impl Answer {
    /// An answer with no body. On the port of a project a refusal is given the
    /// words of its status.
    pub fn refusal(status: u16) -> Self {
        Self { status, kind: "text/plain", cache: "no-store", headers: String::new(), body: Vec::new(), release: false }
    }

    /// A refusal that says `words`.
    pub fn refusal_with(status: u16, words: &str) -> Self {
        Self { body: words.into(), ..Self::refusal(status) }
    }

    pub fn json(body: String) -> Self {
        Self { kind: "application/json", body: body.into_bytes(), ..Self::refusal(200) }
    }

    fn attached() -> Self {
        Self::json(r#"{"attached": true}"#.to_string())
    }

    /// The answer for a project whose files do not answer.
    pub fn unreachable() -> Self {
        Self::refusal_with(503, "not reachable")
    }

    /// The answer as the port of a project gives it: a refusal is an object
    /// whose `error` holds its words.
    fn in_words(self) -> Self {
        if self.status < 400 || self.kind != "text/plain" {
            return self;
        }
        let mut body = String::from("{\"error\": ");
        let words =
            if self.body.is_empty() { words_of(self.status).into() } else { String::from_utf8_lossy(&self.body) };
        pyvalue::write_string(&mut body, &words);
        body.push('}');
        Self { kind: "application/json", body: body.into_bytes(), ..self }
    }
}

/// What a refusal with `status` says when its route says nothing.
fn words_of(status: u16) -> &'static str {
    match status {
        400 => "the request is not one this address takes",
        403 => "the address is not allowed",
        404 => "nothing is at this address",
        405 => "the address does not take this kind of request",
        408 => "the request took too long to arrive",
        409 => "another change came first",
        410 => "the review is over",
        411 => "the request does not say how long it is",
        413 => "the request is too large",
        416 => "the file has no such part",
        422 => "the request cannot be done",
        431 => "the head of the request is too large",
        501 => "the request is sent in a form the review service does not read",
        502 => "a program the review service asked did not answer",
        503 => "the review service cannot answer now",
        _ => "the review service met a fault",
    }
}

/// What a request is told whose project is released before it is answered.
const RELEASED: &str = "the project was released";

/// Writes to both logs that the project at `vault` is not reachable.
fn report_unreachable(vault: PathBuf) {
    fault::report(&format!("{}: not reachable now", vault.display()));
    fault::write_project_apart(vault, "not reachable now: this project's files do not answer".to_string());
}

/// `text`, a part of an address, with each `%XX` taken as its byte and each `+`
/// as a space, as Python's `parse_qs` decodes a name or a value of a query.
pub fn decode_query(text: &str) -> Vec<u8> {
    let bytes = text.as_bytes();
    let digit = |at: usize| bytes.get(at).and_then(|&byte| char::from(byte).to_digit(16));
    let mut out = Vec::with_capacity(bytes.len());
    let mut at = 0;
    while at < bytes.len() {
        match (bytes[at], digit(at + 1), digit(at + 2)) {
            (b'%', Some(high), Some(low)) => {
                out.push((high * 16 + low) as u8);
                at += 2;
            }
            (b'+', ..) => out.push(b' '),
            (byte, ..) => out.push(byte),
        }
        at += 1;
    }
    out
}

/// Whether `word` is 16 to 128 ASCII letters and digits, the form of a nonce
/// and of a challenge.
fn is_word_of_a_call(word: &[u8]) -> bool {
    (16..=128).contains(&word.len()) && word.iter().all(u8::is_ascii_alphanumeric)
}

/// The review id that `name`, a part of an address, spells: 1 to 80 letters,
/// digits, `_` and `-`. None for anything else.
pub fn read_review_id(name: &str) -> Option<String> {
    let id = String::from_utf8(decode_query(name)).ok()?;
    let spelled = id.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"_-".contains(&byte));
    (spelled && (1..=80).contains(&id.len())).then_some(id)
}

/// Whether `name` is one of the two names of `port`, after `scheme`.
fn names_port(name: &str, scheme: &str, port: u16) -> bool {
    ["127.0.0.1", "localhost"].iter().any(|host| name.eq_ignore_ascii_case(&format!("{scheme}{host}:{port}")))
}

/// Whether the one `Host` line of `request` names `port` of this machine.
fn is_local(port: u16, request: &Request) -> bool {
    matches!(request.hosts.as_slice(), [host] if names_port(host, "", port))
}

/// Whether the one `Origin` line of `request` is that of the pages of `port`.
fn is_from_own_page(port: u16, request: &Request) -> bool {
    matches!(request.origins.as_slice(), [origin] if names_port(origin, "http://", port))
}

struct Server {
    poll: Poll,
    listeners: HashMap<Token, Listener>,
    /// The attached projects by their ports.
    projects: HashMap<u16, Served>,
    connections: HashMap<Token, Connection>,
    next_token: usize,
    /// The listeners the system refused a connection, and when to accept again.
    retry: Vec<Token>,
    retry_at: Option<Instant>,
    main_port: u16,
    /// The Compass home.
    home: PathBuf,
    stamp: crate::Stamp,
    /// Set once a handover is asked for: the time by which the projects are
    /// handed on whatever is still being answered.
    handover: Option<Instant>,
    /// The inherited projects that are not attached yet.
    pending: Pending,
    /// When the inherited projects are given up, set while no project is
    /// attached.
    drop_pending_at: Option<Instant>,
    /// When the machine record is to be written again.
    record_at: Option<Instant>,
    /// The machine secret, which opens `/attach`.
    secret: String,
    challenges: Challenges,
    table: Table,
    assets: Arc<Assets>,
    attaches: Attaches,
    /// The write lane of every project.
    posts: Posts,
    /// The reads that run beside the workers.
    apart: Apart,
    /// Counts the jobs of checks.
    check_turn: u64,
    /// The changes of the pages' folders that are not told yet.
    gathered: HashMap<PathBuf, Gathered>,
    outcomes: Receiver<(Arc<Progress>, Outcome)>,
    reply_sender: Sender<Reply>,
    replies: Receiver<Reply>,
    waker: Arc<Waker>,
    /// Whether a proved attach or a request with the page token arrived, from
    /// which on a process with no project ends.
    used: bool,
    /// When a process that inherited projects counts as used with no attach: the
    /// release time, which leaves its client's attach time to arrive.
    used_at: Option<Instant>,
    times: Times,
    folders: Folders,
    /// The routes of the main page.
    main_page: Home,
    /// Set once the process is ending: the time by which the loop ends.
    end_by: Option<Instant>,
}

impl Server {
    fn token(&mut self) -> Token {
        let token = Token(self.next_token);
        self.next_token += 1;
        token
    }

    fn listen(&mut self, token: Token, port: u16, socket: std::net::TcpListener) -> io::Result<()> {
        let mut socket = TcpListener::from_std(socket);
        self.poll.registry().register(&mut socket, token, Interest::READABLE)?;
        self.listeners.insert(token, Listener { port, socket });
        Ok(())
    }

    fn unlisten(&mut self, port: u16) {
        let registry = self.poll.registry();
        self.listeners.retain(|_, listener| {
            let keep = listener.port != port;
            if !keep {
                let _ = registry.deregister(&mut listener.socket);
            }
            keep
        });
    }

    fn accept(&mut self, from: Token) {
        loop {
            let Some(listener) = self.listeners.get(&from) else {
                return;
            };
            let port = listener.port;
            match listener.socket.accept() {
                Ok((mut stream, _)) => {
                    let token = self.token();
                    let _ = stream.set_nodelay(true);
                    if let Err(error) = self.poll.registry().register(&mut stream, token, Interest::READABLE) {
                        fault::report(&format!("register: {error}"));
                        continue;
                    }
                    let connection = Connection {
                        stream,
                        port,
                        input: Vec::new(),
                        output: Vec::new(),
                        sent: 0,
                        close_after: false,
                        refused: false,
                        taking: None,
                        file: None,
                        is_sending_file: false,
                        navigates: false,
                        waiting: false,
                        ended: false,
                        caller: None,
                        page: None,
                        due: Some(Instant::now() + REQUEST_WAIT),
                        interest: Interest::READABLE,
                    };
                    self.connections.insert(token, connection);
                }
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => return,
                Err(error)
                    if matches!(
                        error.kind(),
                        io::ErrorKind::Interrupted | io::ErrorKind::ConnectionAborted | io::ErrorKind::ConnectionReset
                    ) => {}
                Err(error) => {
                    fault::report(&format!("accept: {error}"));
                    self.retry.push(from);
                    self.retry_at = Some(Instant::now() + ACCEPT_RETRY);
                    return;
                }
            }
        }
    }

    fn close(&mut self, token: Token) {
        if let Some(mut connection) = self.connections.remove(&token) {
            if let Some(caller) = &connection.caller {
                caller.close();
            }
            let _ = self.poll.registry().deregister(&mut connection.stream);
            self.attaches.forget(token);
            self.main_page.forget(token);
            self.apart.leave(token);
            if let Some(mut page) = connection.page {
                let port = connection.port;
                self.guarded(port, |server| {
                    if let Some(check) = page.check.take() {
                        server.push_job(port, Job::Leave(check));
                    }
                    server.page_left(port, page);
                });
            }
        }
    }

    /// Ends the connections that `ends` picks: one with an answer on its way
    /// closes once it is sent, one with a request that is not yet whole is told
    /// `reason` as a text, and an idle one closes at once. One that waits for a post
    /// stays for its answer.
    fn retire(&mut self, ends: impl Fn(&Connection) -> bool, reason: &str) {
        let is_picked = |token: Token, connection: &Connection| ends(connection) && !self.posts.is_awaited_by(token);
        let picked: Vec<Token> = self
            .connections
            .iter()
            .filter(|&(&token, connection)| is_picked(token, connection))
            .map(|(&token, _)| token)
            .collect();
        for token in picked {
            let Some(connection) = self.connections.get_mut(&token) else {
                continue;
            };
            if connection.has_unsent() || connection.refused {
                connection.close_after = true;
                continue;
            }
            connection.read_arrived();
            if connection.input.is_empty() && connection.taking.is_none() {
                self.close(token);
            } else {
                let is_head = connection.input.starts_with(b"HEAD ");
                connection.refuse(&Answer::refusal_with(503, reason), is_head);
                self.drive(token);
            }
        }
    }

    /// Registers `interest`; with `rearm`, registers it even when it is held,
    /// which makes the poll report a ready socket again.
    fn watch_socket(&mut self, token: Token, interest: Interest, rearm: bool) {
        if let Some(connection) = self.connections.get_mut(&token)
            && (rearm || connection.interest != interest)
        {
            connection.interest = interest;
            // A socket the poll does not hold is never reported again.
            if let Err(error) = self.poll.registry().reregister(&mut connection.stream, token, interest) {
                fault::report(&format!("register: {error}"));
                self.close(token);
            }
        }
    }

    /// Moves a connection on: sends what it holds, then answers the next
    /// request, then reads. A connection with unsent output reads nothing, so
    /// a client that does not read its answers gets no more of them made.
    fn drive(&mut self, token: Token) {
        let mut chunk = [0u8; CHUNK];
        for _ in 0..TURN {
            let Some(connection) = self.connections.get_mut(&token) else {
                return;
            };
            let sent = connection.sent;
            while connection.has_unsent() {
                match connection.stream.write(&connection.output[connection.sent..]) {
                    Ok(0) => return self.close(token),
                    Ok(n) => connection.sent += n,
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                    Err(_) => return self.close(token),
                }
            }
            if connection.has_unsent() {
                if !connection.refused {
                    connection.due = Some(give_up_at(connection.due, connection.sent > sent, Instant::now()));
                }
                return self.watch_socket(token, Interest::WRITABLE, false);
            }
            if !connection.output.is_empty() {
                connection.output = Vec::new();
                connection.sent = 0;
                if !connection.refused {
                    connection.due = None;
                }
                if let Some(part) = connection.file.take() {
                    connection.waiting = true;
                    let port = connection.port;
                    self.read_part(token, port, part);
                    return self.watch_socket(token, Interest::READABLE, false);
                }
                connection.is_sending_file &= connection.waiting;
                if connection.page.as_ref().is_some_and(|page| page.wanted) {
                    let port = connection.port;
                    self.push_checks(port);
                    continue;
                }
            }
            if connection.waiting {
                // A part that waits for its turn is let go once its client left.
                if self.apart.is_queued(token) {
                    match connection.stream.peek(&mut chunk[..1]) {
                        Ok(0) => return self.close(token),
                        Err(error) if !is_passing(&error) => return self.close(token),
                        _ => {}
                    }
                }
                // On the main port, where an attach is waited for, what
                // arrives is kept for after the answer, so that the end of the
                // client's sending is seen at once.
                if connection.port != self.main_port || connection.input.len() >= AHEAD {
                    return self.watch_socket(token, Interest::READABLE, false);
                }
                match connection.stream.read(&mut chunk) {
                    Ok(0) => {
                        // An attach that waits for its turn is not started.
                        // One that runs is answered: its thread keeps no
                        // project when this comes before its write.
                        connection.ended = true;
                        if !self.attaches.forget(token) {
                            return self.watch_socket(token, Interest::READABLE, false);
                        }
                        connection.close_after = true;
                        return self.reply(token, Answer::refusal(503));
                    }
                    Ok(n) => connection.input.extend_from_slice(&chunk[..n]),
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                        return self.watch_socket(token, Interest::READABLE, false);
                    }
                    Err(_) => return self.close(token),
                }
                continue;
            }
            let held = connection.page.is_some();
            if !held && connection.close_after {
                if !connection.refused {
                    return self.close(token);
                }
                let _ = connection.stream.shutdown(Shutdown::Write);
            } else if !held {
                if let Some(taking) = &connection.taking {
                    if connection.input.len() >= taking.length {
                        self.take_body(token);
                        continue;
                    }
                } else {
                    match parse_head(&connection.input) {
                        Parsed::Incomplete => {
                            if !connection.input.is_empty() {
                                connection.due.get_or_insert_with(|| Instant::now() + REQUEST_WAIT);
                            }
                        }
                        Parsed::Invalid(status) => {
                            let is_head = connection.input.starts_with(b"HEAD ");
                            self.refuse(token, Answer::refusal(status), is_head);
                            continue;
                        }
                        Parsed::Complete(request, used) => {
                            connection.input.drain(..used);
                            self.admit(token, request);
                            continue;
                        }
                    }
                }
            }
            match connection.stream.read(&mut chunk) {
                // The client left, which is how the end of a page is known.
                Ok(0) => return self.close(token),
                // What follows a refused request or a page's request is dropped.
                Ok(n) if !held && !connection.refused => connection.input.extend_from_slice(&chunk[..n]),
                Ok(_) => {}
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => {
                    return self.watch_socket(token, Interest::READABLE, false);
                }
                Err(_) => return self.close(token),
            }
        }
        // The turn is over with work possibly left: a writable socket brings
        // the connection back after the others.
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
    }

    /// Runs `work`, the loop's work for the project on `port`, so that its
    /// panic stays the project's; None when it panicked. A port with no project
    /// runs it as it is.
    fn guarded<T>(&mut self, port: u16, work: impl FnOnce(&mut Self) -> T) -> Option<T> {
        match self.projects.get(&port).map(|project| project.shared.vault.clone()) {
            Some(vault) => fault::guard(Context::Loop(vault), || work(self)),
            None => Some(work(self)),
        }
    }

    /// `answer` as `port` gives it.
    fn dress(&self, port: u16, answer: Answer) -> Answer {
        if port == self.main_port { answer } else { answer.in_words() }
    }

    /// Refuses the request of the connection of `token` before it is whole.
    fn refuse(&mut self, token: Token, answer: Answer, is_head: bool) {
        if let Some(port) = self.connections.get(&token).map(|connection| connection.port) {
            let answer = self.dress(port, answer);
            if let Some(connection) = self.connections.get_mut(&token) {
                connection.refuse(&answer, is_head);
            }
        }
    }

    /// Writes `answer` to the connection of `token`, which the loop then sends.
    /// One that is being sent a file cannot be answered, and closes.
    fn reply(&mut self, token: Token, answer: Answer) {
        if let Some(dropped) = self.pending.settle(token, answer.status, Instant::now()) {
            if dropped {
                self.mark_record();
            }
            return;
        }
        let clicked = self.main_page.take_click(token).map(|click| {
            let form = |vault: &Path| normcase(vault.as_os_str());
            let served = self.projects.iter().find(|(_, project)| form(&project.shared.vault) == form(&click.vault));
            click.answer(answer.status, served.map(|(&port, project)| (port, project.shared.secret.as_str())))
        });
        let Some(connection) = self.connections.get(&token) else {
            return;
        };
        if connection.is_sending_file {
            return self.close(token);
        }
        let answer = self.dress(connection.port, clicked.unwrap_or(answer));
        if let Some(connection) = self.connections.get_mut(&token) {
            connection.waiting = false;
            let keep = !connection.close_after;
            connection.write_answer(&answer, false, keep);
            // A socket with room to write brings the connection back.
            self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
        }
    }

    /// Sends the connection of `token` the answer whose body is `part`.
    fn send_file(&mut self, token: Token, answer: Answer, part: FilePart) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let keep = !connection.close_after;
        connection.write_head(&answer, part.len(), keep);
        connection.is_sending_file = true;
        self.send_part(token, part);
    }

    /// Reads the next bytes of `part` for the connection of `token`, which closes
    /// when they cannot be read.
    fn read_part(&mut self, token: Token, port: u16, mut part: FilePart) {
        let vault = self.projects.get(&port).map(|project| project.shared.vault.clone());
        let is_started = vault.is_some_and(|vault| {
            let path = Some(part.path().to_path_buf());
            let read = Box::new(move || Done::Part(part.read_next().is_ok().then_some(part)));
            let whom = For { path, port, token, limit: PAGE_LIMIT };
            self.apart.start(whom, Context::Project(vault), read, &self.reply_sender, &self.waker)
        });
        if !is_started {
            self.close(token);
        }
    }

    /// Sends the connection of `token` what is read of `part`.
    fn send_part(&mut self, token: Token, mut part: FilePart) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        connection.output.append(&mut part.take_ready());
        connection.waiting = false;
        if !part.is_read() {
            connection.file = Some(part);
        }
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
    }

    /// Checks the head of a request that arrived whole: one that is refused is
    /// answered before its body is read.
    fn admit(&mut self, token: Token, request: Request) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let port = connection.port;
        connection.due.get_or_insert_with(|| Instant::now() + REQUEST_WAIT);
        let checked =
            self.guarded(port, |server| server.check(port, &request)).unwrap_or_else(|| Err(Answer::refusal(500)));
        let is_head = request.method == "HEAD";
        let length = request.length.unwrap_or(0);
        match checked {
            Ok(target) => {
                if let Some(connection) = self.connections.get_mut(&token) {
                    // `check` has held the length to a limit that fits.
                    let length = length as usize;
                    connection.input.reserve_exact(length.saturating_sub(connection.input.len()));
                    connection.taking = Some(Taking { request, target, length });
                }
            }
            Err(answer) if length > 0 => self.refuse(token, answer, is_head),
            Err(answer) => {
                let answer = self.dress(port, answer);
                if let Some(connection) = self.connections.get_mut(&token) {
                    connection.due = None;
                    connection.close_after = !request.keep_alive;
                    connection.write_answer(&answer, is_head, request.keep_alive);
                }
            }
        }
    }

    /// Who is to answer `request` on `port`, whose body has not arrived, or the
    /// refusal.
    fn check(&self, port: u16, request: &Request) -> Result<Target, Answer> {
        let length = request.length.unwrap_or(0);
        if port == self.main_port {
            let (most, refusal) = match request.path.as_str() {
                "/attach" => (ATTACH_BODY, 403),
                "/handover" => (STOP_BODY, 403),
                _ => (MAIN_BODY, 413),
            };
            return if length > most { Err(Answer::refusal(refusal)) } else { Ok(Target::Main) };
        }
        if !is_local(port, request) || (request.method == "POST" && !is_from_own_page(port, request)) {
            return Err(Answer::refusal(403));
        }
        let Some(project) = self.projects.get(&port) else {
            return Err(Answer::refusal(404));
        };
        match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/ping") if length <= STOP_BODY => return Ok(Target::Ping),
            ("POST", "/stop") if length <= STOP_BODY => return Ok(Target::Stop),
            ("GET", "/ping") => return Err(Answer::refusal(413)),
            ("POST", "/stop") => return Err(Answer::refusal(403)),
            (_, "/ping" | "/stop") => return Err(Answer::refusal(405)),
            _ => {}
        }
        let found = routes::find(routes::TABLES, request, &project.shared.secret);
        let (route, address) = found.map_err(Answer::refusal)?;
        fault::inject::at_loop(&address.id);
        Ok(Target::Route(route, address))
    }

    /// Takes the body that has arrived whole, and answers its request.
    fn take_body(&mut self, token: Token) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let Some(Taking { mut request, target, length }) = connection.taking.take() else {
            return;
        };
        if length > 0 {
            let behind = connection.input.split_off(length);
            request.body = mem::replace(&mut connection.input, behind);
        }
        connection.due = None;
        // The connection closes once the answer is sent, which a thread may make.
        connection.close_after = !request.keep_alive;
        connection.navigates = request.fetch_mode.as_deref() == Some("navigate");
        self.handle(token, request, target);
    }

    fn handle(&mut self, token: Token, request: Request, target: Target) {
        let Some(port) = self.connections.get(&token).map(|connection| connection.port) else {
            return;
        };
        let (is_head, keep_alive) = (request.method == "HEAD", request.keep_alive);
        let answer = self
            .guarded(port, |server| server.route(token, port, request, target))
            .unwrap_or_else(|| Some(Answer::refusal(500)));
        let Some(answer) = answer else {
            return;
        };
        let answer = self.dress(port, answer);
        if let Some(connection) = self.connections.get_mut(&token) {
            let keep = keep_alive && !answer.release;
            connection.waiting = false;
            connection.close_after = !keep;
            connection.write_answer(&answer, is_head, keep);
        }
        if answer.release {
            self.release(port);
            // At once: the project the human stopped is not to be inherited.
            self.keep_record();
        }
    }

    /// The answer to `request` on `port`, None when a thread makes it or the
    /// connection is held open for a page.
    fn route(&mut self, token: Token, port: u16, request: Request, target: Target) -> Option<Answer> {
        let project = self.projects.get(&port).map(|project| Arc::clone(&project.shared));
        match (target, project) {
            (Target::Main, _) => self.route_main(token, port, &request),
            (_, None) => Some(Answer::refusal(404)),
            (Target::Ping, Some(project)) => Some(self.ping(port, &project.secret, &request.query)),
            (Target::Stop, Some(project)) => Some(self.stop(&project, &request)),
            (Target::Route(route, address), Some(project)) => self.start_route(token, project, route, address, request),
        }
    }

    /// The answer to `request` on the main port, None when a thread makes it or
    /// the connection is held open for a main page.
    fn route_main(&mut self, token: Token, port: u16, request: &Request) -> Option<Answer> {
        if Home::owns(&request.path) {
            return self.take_main_page(token, request, is_local(port, request));
        }
        if !is_local(port, request) {
            return Some(Answer::refusal(403));
        }
        fault::inject::at_main_request(&request.path);
        Some(match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/ping") => self.ping(port, &self.secret, &request.query),
            ("POST", "/attach") => return self.attach(token, request),
            ("POST", "/handover") => self.ask_handover(request),
            (_, "/ping" | "/attach" | "/handover") => Answer::refusal(405),
            _ => Answer::refusal(404),
        })
    }

    /// Starts `route` of `project` on its lane, for the connection of `token`, which waits for
    /// its answer.
    fn start_route(
        &mut self,
        token: Token,
        project: Arc<Shared>,
        route: &'static Route,
        address: Address,
        request: Request,
    ) -> Option<Answer> {
        let port = project.port;
        if let Access::Proof(name) = route.access
            && !self.is_proved(port, &project.secret, name, &request)
        {
            return Some(Answer::refusal(403));
        }
        if route.lane != Lane::Page && self.is_unreachable(port) {
            return Some(Answer::unreachable());
        }
        self.connections.get_mut(&token)?.waiting = true;
        let asked = Box::new(Asked { token, since: Instant::now(), route, address, request });
        match route.lane {
            Lane::Read | Lane::Page => self.push_job(port, Job::Route(asked)),
            Lane::Write => {
                self.posts.push(project, asked);
                self.start_posts();
            }
        }
        None
    }

    fn start_posts(&mut self) {
        for token in self.posts.start(&self.reply_sender, &self.waker) {
            self.reply(token, Answer::refusal(500));
        }
    }

    /// Whether a read of the project on `port` is over its limit.
    fn is_unreachable(&self, port: u16) -> bool {
        let is_stalled = |project: &Served| project.worker.unreachable || self.posts.is_stalled(&project.shared);
        self.projects.get(&port).is_some_and(is_stalled)
    }

    /// A request of the routes of `home`.
    fn take_main_page(&mut self, token: Token, request: &Request, is_local: bool) -> Option<Answer> {
        let is_idle = self.projects.is_empty();
        let taken =
            fault::guard(Context::Service, || self.main_page.take(token, request, is_local, &self.secret, is_idle));
        let Some(taken) = taken else {
            self.renew_main_page();
            return Some(Answer { headers: home::HEADERS.into(), ..Answer::refusal(500) });
        };
        let connection = self.connections.get_mut(&token)?;
        match taken {
            Take::Answer(answer) => {
                self.used |= answer.status != 403;
                return Some(answer);
            }
            Take::Wait => connection.waiting = true,
            Take::Hold => {
                connection.page = Some(Page::default());
                write_stream_head(&mut connection.output, home::HEADERS);
            }
        }
        self.used = true;
        None
    }

    /// Puts a new state in the place of the one that a panic of the routes of
    /// `home` left half changed. The connections it had are closed.
    fn renew_main_page(&mut self) {
        let held = self.main_page.connections();
        self.main_page = Home::new(&self.home, self.times, Arc::clone(&self.waker));
        self.main_page.stay_for_page();
        for token in held {
            self.close(token);
        }
    }

    /// Does what the routes of `home` have due.
    fn run_main_page(&mut self, now: Instant) {
        let connections = &self.connections;
        let is_behind =
            |token| connections.get(&token).is_some_and(|held: &Connection| held.output.len() - held.sent > BEHIND);
        let mut acts = Vec::new();
        let is_done = fault::guard(Context::Service, || self.main_page.run(now, is_behind, &mut acts)).is_some();
        if !is_done {
            self.renew_main_page();
            // The connections of its clicks are closed.
            acts.retain(|act| !matches!(act, Act::Attach(..)));
        }
        for act in acts {
            match act {
                Act::Answer(tokens, answer) => {
                    for token in tokens {
                        self.reply(token, answer.clone());
                    }
                }
                Act::Event(tokens, text) => {
                    for token in tokens {
                        if let Some(connection) = self.connections.get_mut(&token) {
                            connection.output.extend_from_slice(text.as_bytes());
                            self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
                        }
                    }
                }
                Act::Attach(token, _) if self.handover.is_some() => self.reply(token, Answer::unreachable()),
                Act::Attach(token, vault) => self.queue_attach(token, vault),
            }
        }
    }

    /// Gives the worker of the project on `port` another job. With the project
    /// gone the job is dropped.
    fn push_job(&mut self, port: u16, job: Job) {
        if let Some(project) = self.projects.get_mut(&port) {
            project.worker.push(job);
            self.pump(port);
        }
    }

    /// Starts the next job of the project on `port`, if none runs.
    fn pump(&mut self, port: u16) {
        loop {
            let Some(project) = self.projects.get_mut(&port) else {
                return;
            };
            let start = Start {
                project: &project.shared,
                review: project.review.as_ref(),
                memory: &mut project.memory,
                changed: &mut project.changed,
                replies: &self.reply_sender,
                waker: &self.waker,
            };
            // A job that cannot be started is over, and the one after it is tried.
            match project.worker.start_next(start) {
                Ok(()) => return,
                Err(failed) => self.give_up_job(port, failed),
            }
        }
    }

    /// Goes on without what `failed`, a job of the project on `port`, was to find.
    fn give_up_job(&mut self, port: u16, failed: Running) {
        if let Some(project) = self.projects.get_mut(&port)
            && failed.is_reading
        {
            project.clock.read(Instant::now(), self.times, None);
        }
        if let Some(token) = failed.token {
            self.reply(token, Answer::refusal(500));
        }
        let had_checks = !failed.checked.is_empty();
        for token in failed.checked {
            self.close(token);
        }
        if had_checks {
            self.push_checks(port);
        }
    }

    /// Takes what the workers and the posts have done.
    fn take_replies(&mut self) {
        while let Ok(reply) = self.replies.try_recv() {
            let Reply { port, serial, done, memory, wakes } = reply;
            if let Some(token) = self.posts.finish(serial) {
                // A post that has begun is answered though its project is gone.
                let is_done = self.guarded(port, |server| server.take_answer(token, done));
                if is_done.is_none()
                    && let Some(token) = token
                {
                    self.reply(token, Answer::refusal(500));
                }
                self.start_posts();
            } else if let Some(token) = self.apart.finish(serial) {
                if let Some(token) = token
                    && self.guarded(port, |server| server.take_apart(token, done)).is_none()
                {
                    self.close(token);
                }
                for token in self.apart.start_waiting(&self.reply_sender, &self.waker) {
                    self.close(token);
                }
            } else {
                let project = self.projects.get_mut(&port);
                let Some((project, ended)) = project.and_then(|project| {
                    let ended = project.worker.finish(serial)?;
                    Some((project, ended))
                }) else {
                    // The project was released while the job ran.
                    if let Some(Done::Checked(checks)) = done {
                        self.stop_checks(checks);
                    }
                    continue;
                };
                if memory.is_some() {
                    project.memory = memory;
                    project.clock.keep_watch(Instant::now(), self.times);
                }
                let token = ended.token;
                if self.guarded(port, |server| server.take_done(port, ended, done)).is_none()
                    && let Some(token) = token
                {
                    self.reply(token, Answer::refusal(500));
                }
                self.pump(port);
            }
            if wakes {
                if let Some(project) = self.projects.get_mut(&port) {
                    note_change(&mut project.changed, PAGES.to_string());
                }
                self.guarded(port, |server| {
                    server.want_checks(port, |_| true);
                    // What was saved may have ended the last open review.
                    server.start_release(port);
                });
            }
            // While no job has the memory, none waits for it either.
            if let Some(memory) = self.projects.get_mut(&port).and_then(|project| project.memory.as_mut()) {
                memory.viewers.kept.rest();
            }
        }
    }

    /// Goes on with the connection of `token`, for which a read apart has ended.
    fn take_apart(&mut self, token: Token, done: Option<Done>) {
        match done {
            Some(Done::Part(Some(part))) => self.send_part(token, part),
            Some(Done::Answer(answer)) => self.reply(token, answer),
            // A file that ends early closes here; one asking for words does not.
            _ => self.reply(token, reload::build_bare(self.count_refused(token))),
        }
    }

    /// How often pages of the project of the connection `token` were refused since
    /// the last one that came.
    fn count_refused(&self, token: Token) -> u32 {
        let port = self.connections.get(&token).map(|connection| connection.port);
        port.and_then(|port| self.projects.get(&port)).map_or(0, |project| project.worker.refused)
    }

    /// Answers the connection of `token` with what a route gave, None when it
    /// panicked.
    fn take_answer(&mut self, token: Option<Token>, done: Option<Done>) {
        match (token, done) {
            (Some(token), Some(Done::Answer(answer))) => self.reply(token, answer),
            (Some(token), Some(Done::File(answer, part))) => self.send_file(token, answer, part),
            (Some(token), _) => self.reply(token, Answer::refusal(500)),
            (None, _) => {}
        }
    }

    /// Applies what `ended`, a job of the project on `port`, found; None when it
    /// panicked.
    fn take_done(&mut self, port: u16, ended: Running, done: Option<Done>) {
        let Some(project) = self.projects.get_mut(&port) else {
            return;
        };
        let now = Instant::now();
        match done {
            None => self.give_up_job(port, ended),
            Some(Done::Reading(open)) => {
                if project.clock.read(now, self.times, Some(open)) {
                    self.release(port);
                }
            }
            Some(Done::Taken) => self.release(port),
            Some(Done::Hold { hold, review }) => {
                match ended.token {
                    Some(token) => self.hold_page(token, port, review, hold),
                    // Its client was told that the folder does not answer.
                    None => self.push_job(port, Job::Leave(hold.check)),
                }
            }
            Some(Done::Checked(checks)) => {
                for (token, found) in checks {
                    self.take_news(token, port, found);
                }
                self.push_checks(port);
            }
            Some(Done::Left) => {}
            done => self.take_answer(ended.token, done),
        }
    }

    /// Answers the requests that wait on the project on `port`, a read of which
    /// is over its limit.
    fn answer_unreachable(&mut self, port: u16) {
        let mut waiting = self.posts.take_waiting(port);
        if let Some(project) = self.projects.get_mut(&port) {
            waiting.append(&mut project.worker.take_refused());
        }
        for token in waiting {
            self.refuse_unreachable(token, port);
        }
    }

    /// Answers the connection of `token` for the project on `port`, whose files
    /// do not answer.
    fn refuse_unreachable(&mut self, token: Token, port: u16) {
        let navigates = self.navigates(token);
        match self.projects.get_mut(&port).filter(|_| navigates) {
            Some(project) => {
                let (assets, refused) = (Arc::clone(&project.shared.assets), project.worker.count_refusal());
                self.send_reload(token, port, assets, refused);
            }
            None => self.reply(token, Answer::unreachable()),
        }
    }

    /// Whether a person waits for a page on the connection of `token`.
    fn navigates(&self, token: Token) -> bool {
        self.connections.get(&token).is_some_and(|connection| connection.navigates)
    }

    /// Answers the connection of `token` with the page that loads again, in the
    /// words of `assets`.
    fn send_reload(&mut self, token: Token, port: u16, assets: Arc<Assets>, refused: u32) {
        let read = Box::new(move || Done::Answer(reload::build(&assets, "unreachable", reload::wait_after(refused))));
        let whom = For { path: None, port, token, limit: READ_LIMIT };
        if !self.apart.start(whom, Context::Service, read, &self.reply_sender, &self.waker) {
            self.reply(token, reload::build_bare(refused));
        }
    }

    /// Marks the projects a read of which is over its limit, and answers those
    /// who have waited long enough for one.
    fn mark_unreachable(&mut self) {
        for token in self.apart.take_stalled() {
            self.reply(token, reload::build_bare(self.count_refused(token)));
        }
        let stalled = |project: &Served| project.worker.time_left().is_some_and(|left| left.is_zero());
        let ports: Vec<u16> =
            self.projects.iter().filter(|(_, project)| stalled(project)).map(|(&port, _)| port).collect();
        for port in ports {
            let was_marked = self.is_unreachable(port);
            if let Some(project) = self.projects.get_mut(&port) {
                project.worker.unreachable = true;
                if !was_marked {
                    report_unreachable(project.shared.vault.clone());
                }
            }
            self.answer_unreachable(port);
        }
        if self.posts.time_left().is_none_or(|left| !left.is_zero()) {
            return;
        }
        let marked: HashSet<u16> = self.projects.keys().copied().filter(|&port| self.is_unreachable(port)).collect();
        let mut told = HashSet::new();
        for (project, token) in self.posts.take_stalled() {
            if let Some(token) = token {
                self.reply(token, Answer::unreachable());
            }
            let port = project.port;
            // One that was released meanwhile has nothing more that waits.
            let is_served = self.projects.get(&port).is_some_and(|served| Arc::ptr_eq(&served.shared, &project));
            if is_served && told.insert(port) {
                if !marked.contains(&port) {
                    report_unreachable(project.vault.clone());
                }
                self.answer_unreachable(port);
            }
        }
        // A post that no longer counts makes room for others.
        self.start_posts();
    }

    /// Holds the connection of `token` open for a page of the project on `port`,
    /// watching the `review` folder and the folder of the page's document.
    fn hold_page(&mut self, token: Token, port: u16, review: PathBuf, hold: Hold) {
        let (Some(project), Some(connection)) = (self.projects.get_mut(&port), self.connections.get_mut(&token)) else {
            return;
        };
        let Hold { folder, opening, check } = hold;
        if project.review.is_none() {
            self.folders.hold(&review);
            project.review = Some(review);
        }
        if let Some(folder) = &folder {
            self.folders.hold(folder);
        }
        project.clock.join();
        connection.waiting = false;
        connection.output.extend_from_slice(&opening);
        connection.page = Some(Page { folder, check: Some(check), wanted: true, ..Page::default() });
        // Sends what was written and reads what arrived while the page waited,
        // the client's leaving included.
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
        // It may have missed a change between its route's reading and the watch.
        self.push_checks(port);
    }

    /// Has the check run of each page of the project on `port` that `picks` picks.
    fn want_checks(&mut self, port: u16, picks: impl Fn(&Page) -> bool) {
        for connection in self.connections.values_mut().filter(|connection| connection.port == port) {
            if let Some(page) = connection.page.as_mut().filter(|page| picks(page)) {
                page.wanted = true;
            }
        }
        self.push_checks(port);
    }

    /// Queues the checks that are to run of the project on `port`, unless some
    /// are queued. One whose client has much yet to take waits until it has.
    fn push_checks(&mut self, port: u16) {
        let Some(project) = self.projects.get_mut(&port).filter(|project| !project.worker.has_checks()) else {
            return;
        };
        let mut wanted: Vec<(bool, u64, Token)> = Vec::new();
        for (&token, connection) in &self.connections {
            let is_behind = connection.output.len() - connection.sent > BEHIND;
            if connection.port == port
                && !is_behind
                && let Some(page) = connection.page.as_ref().filter(|page| page.wanted)
                && let Some(check) = &page.check
            {
                let is_first = project.first.iter().any(|review| check.shows(review));
                wanted.push((!is_first, page.turn, token));
            }
        }
        if wanted.is_empty() {
            project.first.clear();
            return;
        }
        // Those of the reviews that changed come first, then those checked longest
        // ago. The others keep a part of each job, so a review that goes on
        // changing does not hold them up.
        order::sort(&mut wanted);
        let first = wanted.partition_point(|(is_other, ..)| !is_other);
        let others = (wanted.len() - first).min(CHECKS - FIRST_CHECKS);
        wanted.drain((CHECKS - others).min(first)..first);
        self.check_turn += 1;
        let mut checks = Vec::new();
        for (.., token) in wanted.into_iter().take(CHECKS) {
            if let Some(page) = self.connections.get_mut(&token).and_then(|connection| connection.page.as_mut())
                && let Some(check) = page.check.take()
            {
                (page.wanted, page.again, page.turn) = (false, None, self.check_turn);
                checks.push((token, check));
            }
        }
        if !checks.is_empty() {
            self.push_job(port, Job::Check(checks));
        }
    }

    /// Sends the page of `token` what its check found, None when it panicked.
    fn take_news(&mut self, token: Token, port: u16, found: Option<Checked>) {
        let Some(connection) = self.connections.get_mut(&token) else {
            // The client left while the check ran.
            if let Some((check, _)) = found {
                self.push_job(port, Job::Leave(check));
            }
            return;
        };
        let (Some(page), Some((check, news))) = (&mut connection.page, found) else {
            return self.close(token);
        };
        page.check = Some(check);
        page.again = news.again.map(|again| Instant::now() + again);
        let is_silent = news.bytes.is_empty();
        connection.output.extend_from_slice(&news.bytes);
        if news.ends {
            connection.close_after = true;
            if let Some(page) = connection.page.take() {
                self.page_left(port, page);
            }
        } else if is_silent {
            return;
        }
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
    }

    /// Sends the pages of a released project the last bytes of their checks, which
    /// ran as it was released.
    fn stop_checks(&mut self, checks: Vec<(Token, Option<Checked>)>) {
        for (token, found) in checks {
            let last = found.map(|(mut check, _)| check.stop()).unwrap_or_default();
            self.send_last(token, &last);
        }
    }

    /// Sends the connection of `token` the bytes `last`, if there are any, and
    /// closes it.
    fn send_last(&mut self, token: Token, last: &[u8]) {
        if last.is_empty() {
            return self.close(token);
        }
        if let Some(connection) = self.connections.get_mut(&token) {
            connection.output.extend_from_slice(last);
            (connection.close_after, connection.waiting) = (true, false);
            self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
        }
    }

    /// Takes the changes `told` of the watched folders.
    fn take_changes(&mut self, told: Vec<(PathBuf, Told)>) {
        let now = Instant::now();
        for (folder, told) in told {
            let name = match told {
                Told::Changed(name) => name,
                // What changed while the folder was not watched is not known.
                Told::Lost | Told::Watched => String::new(),
            };
            let reviewed: Vec<u16> = self
                .projects
                .iter()
                .filter(|(_, project)| project.review.as_ref() == Some(&folder))
                .map(|(&port, _)| port)
                .collect();
            // The locks and the drafts beside the review files are no news.
            if !name.ends_with(".lock") && !name.ends_with(".tmp") {
                for port in reviewed {
                    if let Some(project) = self.projects.get_mut(&port) {
                        note_change(&mut project.changed, name.clone());
                        if let Some((review, _)) = name.split_once('.') {
                            project.first.retain(|held| held != review);
                            project.first.truncate(FIRST_REVIEWS - 1);
                            project.first.insert(0, review.to_string());
                        }
                    }
                    self.guarded(port, |server| server.want_checks(port, |_| true));
                }
            }
            let is_shown = |connection: &Connection| {
                connection.page.as_ref().is_some_and(|page| page.folder.as_ref() == Some(&folder))
            };
            if self.connections.values().any(is_shown) {
                self.gathered.entry(folder).or_insert(Gathered { since: now, last: now }).last = now;
            }
        }
    }

    /// Runs the checks whose time has come: those of a page that named it, and
    /// those of the pages whose folder changed and rests.
    fn run_checks(&mut self, now: Instant) {
        let mut ports = HashSet::new();
        let gathered: Vec<PathBuf> =
            self.gathered.extract_if(|_, gathered| gathered.due() <= now).map(|(folder, _)| folder).collect();
        for connection in self.connections.values_mut() {
            if let Some(page) = &mut connection.page
                && (page.again.is_some_and(|at| at <= now)
                    || page.folder.as_ref().is_some_and(|folder| gathered.contains(folder)))
            {
                (page.wanted, page.again) = (true, None);
                ports.insert(connection.port);
            }
        }
        for port in ports {
            if !gathered.is_empty()
                && let Some(project) = self.projects.get_mut(&port)
            {
                note_change(&mut project.changed, PAGES.to_string());
            }
            self.guarded(port, |server| server.push_checks(port));
        }
    }

    /// Gives up what a page of the project on `port` held.
    fn page_left(&mut self, port: u16, page: Page) {
        if let Some(folder) = page.folder {
            self.folders.release(&folder);
        }
        if let Some(project) = self.projects.get_mut(&port)
            && project.clock.leave(Instant::now(), self.times)
        {
            self.start_release(port);
        }
    }

    /// Starts the release time of the project on `port` anew, if it has no page,
    /// and reads which reviews are open.
    fn start_release(&mut self, port: u16) {
        if let Some(project) = self.projects.get_mut(&port)
            && project.clock.has_no_page()
        {
            project.clock.start_release(Instant::now(), self.times);
            project.worker.push(Job::Reading { timer: false });
            self.pump(port);
        }
    }

    /// Does what the timers of the project on `port` are due to do.
    fn run_timers(&mut self, port: u16, now: Instant) {
        let Some(project) = self.projects.get_mut(&port) else {
            return;
        };
        fault::inject::at_timer(&project.shared.vault);
        if project.clock.take_watch_end(now)
            && let Some(review) = project.end_watch()
        {
            self.folders.release(&review);
        }
        if project.clock.needs_reading(now) {
            project.clock.await_reading();
            project.worker.push(Job::Reading { timer: true });
            self.pump(port);
        }
    }

    /// `/ping`, in the bytes `reviewpost.py` searches: with a nonce, the proof
    /// of the port's secret and a one-time challenge.
    fn ping(&self, port: u16, secret: &str, query: &str) -> Answer {
        let nonces: Vec<Vec<u8>> = query
            .split('&')
            .filter(|field| !field.is_empty())
            .map(|field| field.split_once('=').unwrap_or((field, "")))
            .filter(|(name, _)| decode_query(name) == b"nonce")
            .map(|(_, value)| decode_query(value))
            .collect();
        let service = r#"{"service": "compass-review""#;
        let nonce = match nonces.as_slice() {
            [] => return Answer::json(format!("{service}}}")),
            [nonce] if is_word_of_a_call(nonce) => String::from_utf8_lossy(nonce),
            _ => return Answer::refusal(400),
        };
        let Ok(challenge) = self.challenges.issue(port) else {
            return Answer::refusal(500);
        };
        let proof = proof::ping_proof(secret, &nonce);
        Answer::json(format!(r#"{service}, "proof": "{proof}", "challenge": "{challenge}"}}"#))
    }

    /// Whether the headers of `request` prove that a holder of `secret` sent
    /// this `POST /<name>` to `port` from the port's own origin; its challenge is
    /// spent.
    fn is_proved(&mut self, port: u16, secret: &str, name: &str, request: &Request) -> bool {
        let (Some(challenge), Some(given)) = (&request.challenge, &request.proof) else {
            return false;
        };
        is_from_own_page(port, request)
            && is_word_of_a_call(challenge.as_bytes())
            && proof::same(given.as_bytes(), proof::call_proof(secret, name, port, challenge, &request.body).as_bytes())
            && self.challenges.spend(port, challenge)
    }

    /// Queues the attach of `{"vault"}`.
    fn attach(&mut self, token: Token, request: &Request) -> Option<Answer> {
        let secret = self.secret.clone();
        if !self.is_proved(self.main_port, &secret, "attach", request) {
            return Some(Answer::refusal(403));
        }
        if self.handover.is_some() {
            return Some(Answer::unreachable());
        }
        self.used = true;
        let body = std::str::from_utf8(&request.body).ok().and_then(pyvalue::loads);
        let Some(vault) = body.as_ref().and_then(|body| body.get("vault")).and_then(Value::as_str) else {
            return Some(Answer::refusal(400));
        };
        self.queue_attach(token, vault.to_string());
        None
    }

    /// Queues the attach of `vault` for the connection of `token`, which waits
    /// for its answer.
    fn queue_attach(&mut self, token: Token, vault: String) {
        if let Some(connection) = self.connections.get_mut(&token) {
            connection.waiting = true;
            let caller = Caller::of(&connection.stream);
            connection.caller = Some(Arc::clone(&caller));
            self.attaches.push(token, vault, Some(caller));
            self.start_attaches();
        }
    }

    /// Starts the queued attaches whose turn has come.
    fn start_attaches(&mut self) {
        for (token, status) in self.attaches.start() {
            let answer = if status == 503 { Answer::unreachable() } else { Answer::refusal(status) };
            self.reply(token, answer);
        }
    }

    fn ask_handover(&mut self, request: &Request) -> Answer {
        let secret = self.secret.clone();
        if !self.is_proved(self.main_port, &secret, "handover", request) {
            return Answer::refusal(403);
        }
        if self.handover.is_none() {
            self.handover = Some(Instant::now() + HANDOVER_WAIT);
            // A page refused before the end loads again from the successor.
            for project in self.projects.values_mut() {
                project.worker.is_ending = true;
            }
            // The successor attaches the inherited projects, which no client
            // waits for.
            for token in self.pending.halt() {
                self.attaches.cancel(token);
            }
            // A client that waits behind one of them is told to ask again.
            self.start_attaches();
            // Written at once, so that a process ended before its wait is over
            // has named its projects.
            self.keep_record();
        }
        Answer::json("{}".to_string())
    }

    /// Writes the machine record of this process, with the projects a successor
    /// is to attach: those it serves and those it has yet to attach.
    fn write_record(&self) -> io::Result<()> {
        let ending = self.handover.is_some();
        let mut listed: Vec<(String, u16)> = self.pending.listed().collect();
        for (&port, project) in &self.projects {
            listed.push((from_os(project.shared.vault.as_os_str()), port));
        }
        records::write_machine_record(&self.home, self.main_port, &self.secret, &self.stamp, &listed, ending)
    }

    /// Brings the machine record up to date, unless it names a successor or the
    /// projects are handed on already.
    fn keep_record(&mut self) {
        self.record_at = None;
        if self.end_by.is_some() || records::names_another_process(&self.home) {
            return;
        }
        if let Err(error) = self.write_record() {
            fault::report(&format!("machine record: {error}"));
        }
    }

    fn mark_record(&mut self) {
        self.record_at.get_or_insert_with(|| Instant::now() + RECORD_WAIT);
    }

    /// Gives up the inherited project of `vault`, if one is held, with its
    /// attach.
    fn drop_pending(&mut self, vault: &str) {
        if let Some(attach) = self.pending.remove(vault) {
            if let Some(token) = attach {
                self.attaches.cancel(token);
            }
            self.mark_record();
        }
    }

    /// Attaches the inherited projects that have no attach at work.
    fn start_pending(&mut self) {
        let next = &mut self.next_token;
        let named = self.pending.start(|| {
            let token = Token(*next);
            *next += 1;
            token
        });
        for (token, vault) in named {
            self.attaches.push(token, vault, None);
        }
        self.start_attaches();
    }

    /// Whether an answer is being made or sent.
    fn is_answering(&self) -> bool {
        self.attaches.is_waiting()
            || self.posts.is_busy()
            || self.connections.values().any(|held| held.waiting || (held.page.is_none() && held.has_unsent()))
    }

    /// Names the projects in the machine record and releases them all. A
    /// connection of a project is closed with no answer, which its client takes
    /// as a reason to connect again, to the successor. One whose post has begun to
    /// write stays for its answer.
    fn hand_over(&mut self) {
        self.keep_record();
        let ports: Vec<u16> = self.projects.keys().copied().collect();
        let queued: Vec<Token> =
            self.listeners.iter().filter(|(_, held)| ports.contains(&held.port)).map(|(&token, _)| token).collect();
        for token in queued {
            self.accept(token);
        }
        let mut unanswered = self.posts.give_up();
        let idle = |token, held: &Connection| {
            ports.contains(&held.port) && !held.has_unsent() && !self.posts.is_awaited_by(token)
        };
        unanswered.extend(self.connections.iter().filter(|&(&token, held)| idle(token, held)).map(|(&token, _)| token));
        for token in unanswered {
            self.close(token);
        }
        for port in ports {
            self.release(port);
        }
    }

    fn stop(&mut self, project: &Shared, request: &Request) -> Answer {
        if !self.is_proved(project.port, &project.secret, "stop", request) {
            return Answer::refusal(403);
        }
        let body = std::str::from_utf8(&request.body).ok().and_then(pyvalue::loads);
        if !matches!(body, Some(Value::Dict(_))) {
            return Answer::refusal(400);
        }
        Answer { release: true, ..Answer::json(r#"{"stopping": true}"#.to_string()) }
    }

    /// Ends the project of `port`: its listener, its connections, its watches
    /// and its timers.
    fn release(&mut self, port: u16) {
        let Some(mut project) = self.projects.remove(&port) else {
            return;
        };
        self.table.lock().served.remove(&project.key);
        self.mark_record();
        if let Some(review) = &project.review {
            self.folders.release(review);
        }
        let mut waiting = project.worker.take_waiting();
        waiting.append(&mut self.posts.take_waiting(port));
        waiting.append(&mut self.apart.release(port));
        for token in waiting {
            if self.navigates(token) {
                let (assets, refused) = (Arc::clone(&project.shared.assets), project.worker.count_refusal());
                self.send_reload(token, port, assets, refused);
            } else {
                self.reply(token, Answer::refusal_with(503, RELEASED));
            }
        }
        // With the project gone, the end of a page starts no timer.
        let pages: Vec<Token> = self
            .connections
            .iter()
            .filter(|(_, connection)| connection.port == port && connection.page.is_some())
            .map(|(&token, _)| token)
            .collect();
        let mut queued: HashMap<Token, Box<dyn Check>> = project.worker.take_checks().into_iter().collect();
        for token in pages {
            let Some(connection) = self.connections.get_mut(&token) else {
                continue;
            };
            let Some(mut page) = connection.page.take() else {
                continue;
            };
            if let Some(folder) = &page.folder {
                self.folders.release(folder);
            }
            match page.check.take().or_else(|| queued.remove(&token)) {
                Some(mut check) => {
                    let last = check.stop();
                    self.send_last(token, &last);
                }
                None => {
                    // Its check runs, and tells its last bytes when it is over.
                    connection.waiting = true;
                    connection.close_after = true;
                    connection.due = Some(Instant::now() + END_WAIT);
                }
            }
        }
        // No file of the project stays open.
        let sending: Vec<Token> = self
            .connections
            .iter()
            .filter(|(_, connection)| connection.port == port && connection.file.is_some())
            .map(|(&token, _)| token)
            .collect();
        for token in sending {
            self.close(token);
        }
        // The connections the listener still holds are taken, so that their
        // requests are answered.
        let queued: Vec<Token> =
            self.listeners.iter().filter(|(_, listener)| listener.port == port).map(|(&token, _)| token).collect();
        for token in queued {
            self.accept(token);
        }
        self.unlisten(port);
        // One that waits yet is answered by its post or its check, and closes.
        for connection in self.connections.values_mut().filter(|connection| connection.port == port) {
            connection.close_after |= connection.waiting;
        }
        self.retire(|connection| connection.port == port && !connection.waiting, RELEASED);
    }

    /// Serves a project that was just attached, and returns the answer to the
    /// attach.
    fn serve(&mut self, attached: Attached) -> Answer {
        let Attached { key, vault, port, secret, listener } = attached;
        let token = self.token();
        if let Err(error) = self.listen(token, port, listener) {
            fault::report(&format!("register: {error}"));
            self.table.lock().served.remove(&key);
            return Answer::refusal(500);
        }
        let shared = Arc::new(Shared {
            vault,
            port,
            secret,
            home: self.home.clone(),
            assets: Arc::clone(&self.assets),
            sessions: Sessions::default(),
            table: self.table.clone(),
        });
        let mut project = Served {
            key,
            shared: Arc::clone(&shared),
            review: None,
            memory: None,
            changed: Vec::new(),
            first: Vec::new(),
            clock: Clock::default(),
            worker: Worker::default(),
        };
        project.worker.is_ending = self.handover.is_some();
        self.projects.insert(port, project);
        self.used = true;
        self.drop_pending(&from_os(shared.vault.as_os_str()));
        self.mark_record();
        fault::inject::at_serve(&shared.vault);
        self.start_release(port);
        Answer::attached()
    }

    /// `serve`, so that its panic stays the project's: a project that was half
    /// added is released.
    fn add_project(&mut self, attached: Attached) -> Answer {
        let (key, vault, port) = (attached.key.clone(), attached.vault.clone(), attached.port);
        fault::guard(Context::Loop(vault), || self.serve(attached)).unwrap_or_else(|| {
            self.release(port);
            self.unlisten(port);
            self.table.lock().served.remove(&key);
            Answer::refusal(500)
        })
    }

    /// Answers the attaches that their threads have done.
    fn take_outcomes(&mut self) {
        while let Ok((progress, outcome)) = self.outcomes.try_recv() {
            let Some((token, vault)) = self.attaches.finish(&progress) else {
                continue;
            };
            // An attach that was given up has been answered.
            let Some(token) = token else {
                self.start_attaches();
                continue;
            };
            let answer = match outcome {
                // An ending process serves nothing more.
                Outcome::Attached(_) if self.end_by.is_some() => Answer::unreachable(),
                Outcome::Attached(attached) => self.add_project(attached),
                Outcome::Known(key) => {
                    let port = self.table.lock().served.get(&key).map(|held| held.port);
                    match port {
                        Some(port) if self.is_unreachable(port) => Answer::unreachable(),
                        Some(port) => {
                            self.guarded(port, |server| server.start_release(port));
                            Answer::attached()
                        }
                        // The project was released meanwhile, so it is attached
                        // anew for a client that still sends.
                        None if self.connections.get(&token).is_none_or(|connection| connection.ended) => {
                            Answer::refusal(503)
                        }
                        None => {
                            let caller = self.connections.get(&token).and_then(|held| held.caller.clone());
                            self.attaches.push_first(token, vault, caller);
                            self.start_attaches();
                            continue;
                        }
                    }
                }
                Outcome::Taken(key) => {
                    let port = self.table.lock().served.get(&key).map(|held| held.port);
                    if let Some(port) = port {
                        self.release(port);
                    }
                    Answer::refusal(409)
                }
                Outcome::Refused(503) => Answer::unreachable(),
                Outcome::Refused(status) => Answer::refusal(status),
            };
            // Another service has the project, so it is not attached again.
            if answer.status == 409 {
                self.drop_pending(&vault);
            }
            self.reply(token, answer);
            self.start_attaches();
        }
    }

    /// Does what is due, and returns how long the loop may sleep: forever when
    /// nothing is pending.
    fn run_due(&mut self) -> Option<Duration> {
        // The answer of a post that ends now has its time to be read.
        if self.end_by.is_some() && self.posts.is_busy() {
            self.end_by = Some(Instant::now() + END_WAIT);
        }
        // What is done already is taken before anything is called late.
        self.take_outcomes();
        self.take_replies();
        let now = Instant::now();
        self.run_main_page(now);
        if self.retry_at.is_some_and(|at| at <= now) {
            self.retry_at = None;
            for token in std::mem::take(&mut self.retry) {
                self.accept(token);
            }
        }
        let timed: Vec<u16> = self
            .projects
            .iter()
            .filter(|(_, project)| project.clock.next_due().is_some_and(|due| due <= now))
            .map(|(&port, _)| port)
            .collect();
        for port in timed {
            if self.guarded(port, |server| server.run_timers(port, now)).is_none()
                && let Some(project) = self.projects.get_mut(&port)
            {
                // No timer stays due, so a fault that repeats waits its time.
                if project.clock.take_watch_end(now)
                    && let Some(review) = project.end_watch()
                {
                    self.folders.release(&review);
                }
                project.clock.read(now, self.times, None);
            }
        }
        let mut told = Vec::new();
        self.folders.retry(now, |folder, what| told.push((folder.to_path_buf(), what)));
        self.take_changes(told);
        self.run_checks(now);
        self.mark_unreachable();
        let silent = self.attaches.give_up(now);
        if !silent.is_empty() {
            for (token, vault) in silent {
                report_unreachable(PathBuf::from(to_os(&vault)));
                self.reply(token, Answer::unreachable());
            }
            self.start_attaches();
        }
        if self.handover.is_some() || !self.projects.is_empty() || self.pending.is_empty() {
            self.drop_pending_at = None;
        } else if *self.drop_pending_at.get_or_insert(now + self.times.release) <= now {
            self.drop_pending_at = None;
            for token in self.pending.clear() {
                self.attaches.cancel(token);
            }
            self.mark_record();
        }
        if self.handover.is_none() && self.pending.retry_at().is_some_and(|at| at <= now) {
            self.start_pending();
        }
        if self.used_at.is_some_and(|at| at <= now) {
            self.used_at = None;
            self.used = true;
        }
        // With no attach under way the record is written now, before the answer
        // that made the change is sent.
        if self.record_at.is_some_and(|at| at <= now || !self.attaches.is_waiting()) {
            self.keep_record();
        }
        if self.end_by.is_none() {
            if self.handover.is_some_and(|by| is_to_hand_over(by, now, self.is_answering())) {
                // Ends whatever is still being attached, whose client sends it
                // again to the successor.
                self.hand_over();
                self.end(now);
            } else if self.used
                && self.projects.is_empty()
                && !self.attaches.is_waiting()
                && !self.posts.is_busy()
                && self.apart.time_left().is_none()
                && self.pending.is_empty()
                && !self.main_page.holds()
            {
                self.end(now);
            }
        }
        let late: Vec<Token> = self
            .connections
            .iter()
            .filter(|(_, connection)| connection.due.is_some_and(|due| due <= now))
            .map(|(&token, _)| token)
            .collect();
        for token in late {
            self.close(token);
        }
        let dues = self.connections.values().filter_map(|connection| connection.due);
        let timers = self.projects.values().filter_map(|project| project.clock.next_due());
        let limits = self.projects.values().filter_map(|project| project.worker.time_left());
        let reads = limits.chain(self.posts.time_left()).chain(self.apart.time_left()).map(|left| now + left);
        let looks = self.connections.values().filter_map(|connection| connection.page.as_ref()?.again);
        // An attach that has added its project answers by itself.
        let attach = self.attaches.time_left(now).map(|left| now + left);
        let due = dues
            .chain(timers)
            .chain(reads)
            .chain(looks)
            .chain(self.gathered.values().map(Gathered::due))
            .chain(attach)
            .chain(fault::flush_repeats(now, false))
            .chain(self.folders.next_retry())
            .chain(self.main_page.next_due(now))
            .chain(self.retry_at)
            .chain(self.handover.filter(|_| self.end_by.is_none()))
            .chain(self.pending.retry_at().filter(|_| self.handover.is_none()))
            .chain(self.drop_pending_at)
            .chain(self.used_at)
            .chain(self.record_at.filter(|_| self.end_by.is_none()))
            .chain(self.end_by)
            .min();
        due.map(|at| at.saturating_duration_since(now))
    }

    /// Takes no further connection, and ends the process once the answers are
    /// read.
    fn end(&mut self, now: Instant) {
        self.end_by = Some(now + END_WAIT);
        // The connections the main port still holds are taken, so that their
        // requests are answered.
        self.accept(MAIN);
        self.unlisten(self.main_port);
        self.retire(|_| true, "the service is ending");
    }

    /// Whether the process has nothing left to do. The threads of the posts that
    /// were given up have until `end_by` to give their locks back.
    fn has_ended(&self) -> bool {
        let is_done = self.connections.is_empty() && self.posts.is_idle();
        !self.posts.is_busy() && self.end_by.is_some_and(|by| is_done || by <= Instant::now())
    }
}

/// Serves until a proved attach has arrived and neither a project nor an attach
/// is left, or the process is ended.
pub fn run(options: Options) -> io::Result<()> {
    let home = std::path::absolute(&options.home)?;
    fault::install(&home);
    let done = serve_until_end(&home, options);
    if let Err(error) = &done {
        fault::report(&format!("serve: {error}"));
    }
    fault::flush_repeats(Instant::now(), true);
    done
}

fn serve_until_end(home: &Path, options: Options) -> io::Result<()> {
    env::set_current_dir(home)?;
    let poll = Poll::new()?;
    let waker = Arc::new(Waker::new(poll.registry(), WAKE)?);
    let socket = open_listener(options.port)?;
    let table = Table::default();
    let assets = Arc::new(Assets::new(home));
    let attacher = Attacher { home: home.to_path_buf(), first_port: options.first_port, table: table.clone() };
    let (outcome_sender, outcomes) = channel();
    let (reply_sender, replies) = channel();
    let mut server = Server {
        poll,
        listeners: HashMap::new(),
        projects: HashMap::new(),
        connections: HashMap::new(),
        next_token: WAKE.0 + 1,
        retry: Vec::new(),
        retry_at: None,
        main_port: options.port,
        home: home.to_path_buf(),
        stamp: options.stamp,
        handover: None,
        // Read before this process writes its own record over it.
        pending: Pending::new(records::read_handover(home)),
        drop_pending_at: None,
        record_at: None,
        used_at: None,
        secret: proof::new_secret()?,
        challenges: Challenges::new()?,
        table,
        assets,
        posts: Posts::default(),
        apart: Apart::default(),
        check_turn: 0,
        gathered: HashMap::new(),
        attaches: Attaches::new(attacher, outcome_sender, Arc::clone(&waker)),
        outcomes,
        reply_sender,
        replies,
        main_page: Home::new(home, options.times, Arc::clone(&waker)),
        waker: Arc::clone(&waker),
        used: false,
        times: options.times,
        folders: Folders::new(waker),
        end_by: None,
    };
    server.listen(MAIN, options.port, socket)?;
    server.used_at = (!server.pending.is_empty()).then(|| Instant::now() + server.times.release);
    server.write_record()?;
    server.start_pending();

    let mut events = Events::with_capacity(128);
    loop {
        let timeout = server.run_due();
        if server.has_ended() {
            return Ok(());
        }
        if let Err(error) = server.poll.poll(&mut events, timeout) {
            if error.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            return Err(error);
        }
        for event in events.iter() {
            match event.token() {
                // Outcomes and replies are taken as the loop comes round.
                WAKE => {
                    let mut told = Vec::new();
                    server.folders.take_changes(|folder, what| told.push((folder.to_path_buf(), what)));
                    server.take_changes(told);
                }
                token if server.listeners.contains_key(&token) => server.accept(token),
                token => server.drive(token),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_client_is_given_up_300_s_after_the_last_byte_it_took() {
        let start = Instant::now();
        let later = |seconds| start + Duration::from_secs(seconds);
        let due = give_up_at(None, false, start);
        assert_eq!(due, later(300));
        assert_eq!(give_up_at(Some(due), false, later(200)), later(300));
        assert_eq!(give_up_at(Some(due), true, later(200)), later(500));
    }

    #[test]
    fn a_handover_waits_4_s_for_an_answer_and_not_at_all_with_none() {
        let start = Instant::now();
        let by = start + HANDOVER_WAIT;
        let later = |ms| start + Duration::from_millis(ms);
        assert!(is_to_hand_over(by, start, false));
        assert!(!is_to_hand_over(by, later(3999), true) && is_to_hand_over(by, later(4000), true));
    }

    #[test]
    fn the_end_of_the_watch_lets_go_what_the_worker_keeps() {
        let folder = env::temp_dir();
        let shared = Shared {
            vault: folder.clone(),
            port: 1,
            secret: String::new(),
            home: folder.clone(),
            assets: Arc::new(Assets::new(&folder)),
            sessions: Sessions::default(),
            table: Table::default(),
        };
        let mut project = Served {
            key: OsString::new(),
            shared: Arc::new(shared),
            review: Some(folder.clone()),
            memory: Some(Box::new(Memory::new(&folder))),
            changed: vec!["a".to_string()],
            first: Vec::new(),
            clock: Clock::default(),
            worker: Worker::default(),
        };
        assert_eq!(project.end_watch(), Some(folder));
        assert!(project.memory.is_none() && project.changed.is_empty() && project.review.is_none());
    }

    #[test]
    fn the_changes_of_a_folder_are_told_once_it_rests_or_after_500_ms() {
        let start = Instant::now();
        let at = |ms| start + Duration::from_millis(ms);
        assert_eq!(Gathered { since: start, last: at(100) }.due(), at(120));
        assert_eq!(Gathered { since: start, last: at(495) }.due(), at(500));
    }

    #[test]
    fn a_refusal_on_the_port_of_a_project_is_an_object_with_its_words() {
        let read = |answer: Answer| {
            let answer = answer.in_words();
            (answer.kind, String::from_utf8(answer.body).unwrap())
        };
        let (kind, body) = read(Answer::refusal_with(409, "a \"new\" note"));
        assert_eq!((kind, &*body), ("application/json", r#"{"error": "a \"new\" note"}"#));
        for status in [400, 403, 404, 405, 408, 409, 410, 411, 413, 416, 422, 431, 500, 501, 502, 503] {
            assert!(read(Answer::refusal(status)).1.len() > 15, "{status}");
        }
        assert_eq!(read(Answer::refusal(304)), ("text/plain", String::new()));
        assert_eq!(read(Answer::json("{}".into())).1, "{}");
    }
}
