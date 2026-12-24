//! The HTTP server: one loop on `mio` for every socket, which sleeps until a
//! socket, a thread or a timer has something for it. The main port takes
//! `/attach` and the routes of `home`, and each attached project is served on a
//! port of its own, with a secret of its own. The loop opens no file of a
//! project: each attach runs on a thread of its own, and each project's files
//! are read by its worker or a thread of `home`, so that a slow or faulty
//! project holds up no other. A project whose read is
//! over its limit is not reachable until the read ends, and its requests that
//! need its files are answered 503. An attach over its limit is given up.
//!
//! A page is an event stream or a live request held open. While a project has
//! one, its review folder is watched, and so is the folder of each page's
//! document. The review folder stays watched for the watch time after the last
//! page left. A project is released by `/stop` on its port, and when its release
//! time passes with no page and no open review. Once a proved attach or a
//! request with the page token has arrived, the process ends as soon as it
//! serves no project, no attach waits and `home` does not hold it.
//!
//! A project whose `serve.json` names another live service is left to it: an
//! attach of it is answered 409, and its release or age timer releases it.
//! `/handover` on the main port ends the process for a successor: it takes no
//! further attach, waits for the answers it is making, names its projects in the
//! machine record, and releases them all. The service that starts next attaches
//! each project the record names. The record names the projects a service serves
//! and those it has yet to attach; the latter keep the process, for at most the
//! release time while no project is attached.

use std::collections::HashMap;
use std::env;
use std::ffi::OsString;
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{Receiver, Sender, channel};
use std::thread;
use std::time::{Duration, Instant};

use mio::net::{TcpListener, TcpStream};
use mio::{Events, Interest, Poll, Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::home::{self, Act, Home, Take};
use crate::http::{Parsed, Request, parse_request, write_response, write_stream_head, write_stream_opening};
use crate::pending::Pending;
use crate::project::{
    Attached, Attacher, Attaches, Caller, Done, Job, Outcome, Reply, STACK, Start, Table, Worker, open_listener,
};
use crate::proof::{self, Challenges};
use crate::pypath::normcase;
use crate::pyvalue::{self, Value, from_os, to_os};
use crate::records;
use crate::timers::{Clock, Times};
use crate::waiting::Project;
use crate::watch::Folders;

/// The token of the main port's listener.
const MAIN: Token = Token(0);
/// The token by which a thread wakes the loop.
const WAKE: Token = Token(1);
/// Reads and requests one connection is served before the others get a turn.
const TURN: u32 = 32;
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
/// The largest body of a `/stop` and of an `/attach`.
const STOP_BODY: usize = 4096;
const ATTACH_BODY: usize = 64 * 1024;
/// The most bytes kept of what a connection sends while its answer is made.
const AHEAD: usize = 128 * 1024;
/// The most bytes a main page may have yet to take and still be sent more.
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
    secret: String,
    vault: PathBuf,
    /// The review folder, while it is held watched.
    review: Option<PathBuf>,
    clock: Clock,
    worker: Worker,
}

/// What an open page holds beside its connection.
struct Page {
    /// The watched folder of its document, None for a main page.
    folder: Option<PathBuf>,
}

struct Connection {
    stream: TcpStream,
    /// The port that accepted it.
    port: u16,
    input: Vec<u8>,
    output: Vec<u8>,
    sent: usize,
    close_after: bool,
    /// The request was refused unread: the rest of it is read and dropped, so
    /// that closing does not reset the connection before the answer arrives.
    refused: bool,
    /// A thread is making the answer, and no further request is read.
    waiting: bool,
    /// The client stopped sending while its answer was made.
    ended: bool,
    /// The client as the thread of its attach sees it.
    caller: Option<Arc<Caller>>,
    /// The page the connection is held open for. It takes no further request,
    /// and lasts until the client leaves or the project is released.
    page: Option<Page>,
    /// When the connection is closed for a request that is not yet whole.
    due: Option<Instant>,
    interest: Interest,
}

impl Connection {
    fn has_unsent(&self) -> bool {
        self.sent < self.output.len()
    }

    /// Answers `status` to the request that is not to be read, and closes the
    /// connection once the client has sent the rest of it.
    fn refuse(&mut self, status: u16, reason: &str) {
        let reason = if self.input.starts_with(b"HEAD ") { "" } else { reason };
        write_response(&mut self.output, status, "text/plain", "", reason.as_bytes(), false);
        self.input = Vec::new();
        self.close_after = true;
        self.refused = true;
        self.due = Some(Instant::now() + REQUEST_WAIT);
    }

    /// Takes into `input` the first bytes the socket holds unread.
    fn read_arrived(&mut self) {
        let mut chunk = [0u8; 4096];
        if let Ok(read) = self.stream.read(&mut chunk) {
            self.input.extend_from_slice(&chunk[..read]);
        }
    }
}

pub struct Answer {
    pub status: u16,
    pub kind: &'static str,
    /// Header lines beside those of every answer, each with its CRLF.
    pub headers: String,
    pub body: String,
    /// The project of the port is released once the answer is made.
    pub release: bool,
}

impl Answer {
    /// An answer with no body.
    pub fn refusal(status: u16) -> Self {
        Self { status, kind: "text/plain", headers: String::new(), body: String::new(), release: false }
    }

    pub fn json(body: String) -> Self {
        Self { kind: "application/json", body, ..Self::refusal(200) }
    }

    fn attached() -> Self {
        Self::json(r#"{"attached": true}"#.to_string())
    }

    /// The answer for a project whose files do not answer.
    pub fn unreachable() -> Self {
        Self { body: "not reachable".to_string(), ..Self::refusal(503) }
    }
}

/// Writes to both logs that the project at `vault` is not reachable.
fn report_unreachable(vault: PathBuf) {
    fault::report(&format!("{}: not reachable now", vault.display()));
    fault::write_project_apart(vault, "not reachable now: this project's files do not answer".to_string());
}

/// `text`, a part of an address, with each `%XX` taken as its byte and each `+`
/// as a space, as Python's `parse_qs` decodes a name or a value of a query.
fn decode_query(text: &str) -> Vec<u8> {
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

/// Whether `query` names the page by 8 to 40 letters and digits.
fn has_page_id(query: &str) -> bool {
    let id = query
        .split('&')
        .filter_map(|field| field.split_once('='))
        .find(|(name, value)| !value.is_empty() && decode_query(name) == b"page")
        .map(|(_, value)| decode_query(value));
    id.is_some_and(|id| (8..=40).contains(&id.len()) && id.iter().all(u8::is_ascii_alphanumeric))
}

/// Whether `name` is one of the two names of `port`, after `scheme`.
fn names_port(name: &str, scheme: &str, port: u16) -> bool {
    ["127.0.0.1", "localhost"].iter().any(|host| name.eq_ignore_ascii_case(&format!("{scheme}{host}:{port}")))
}

/// Starts the thread that builds the waiting list of the project at `vault`:
/// each token sent to it comes back through `replies` with the list as JSON,
/// None when building it panicked, and `waker` wakes the loop.
#[allow(dead_code)]
fn start_lister(
    vault: PathBuf,
    replies: Sender<(Token, Option<String>)>,
    waker: Arc<Waker>,
) -> io::Result<Sender<Token>> {
    let (jobs, queue) = channel();
    thread::Builder::new().name("waiting".into()).stack_size(STACK).spawn(move || {
        let mut project = None;
        for token in queue {
            let list = fault::guard(Context::Project(vault.clone()), || {
                project.get_or_insert_with(|| Project::open(&vault)).format_waiting()
            });
            if list.is_none() {
                // What a panic left half read is not kept.
                project = None;
            }
            if replies.send((token, list)).is_err() {
                return;
            }
            let _ = waker.wake();
        }
    })?;
    Ok(jobs)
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
    attaches: Attaches,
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
            if let Some(page) = connection.page {
                let port = connection.port;
                self.guarded(port, |server| server.page_left(port, page));
            }
        }
    }

    /// Ends the connections that `ends` picks: one with an answer on its way
    /// closes once it is sent, one with a request that is not yet whole is told
    /// `reason`, and an idle one closes at once.
    fn retire(&mut self, ends: impl Fn(&Connection) -> bool, reason: &str) {
        let picked: Vec<Token> =
            self.connections.iter().filter(|(_, connection)| ends(connection)).map(|(&token, _)| token).collect();
        for token in picked {
            let Some(connection) = self.connections.get_mut(&token) else {
                continue;
            };
            if connection.has_unsent() || connection.refused {
                connection.close_after = true;
                continue;
            }
            connection.read_arrived();
            if connection.input.is_empty() {
                self.close(token);
            } else {
                connection.refuse(503, reason);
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
        let mut chunk = [0u8; 4096];
        for _ in 0..TURN {
            let Some(connection) = self.connections.get_mut(&token) else {
                return;
            };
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
                return self.watch_socket(token, Interest::WRITABLE, false);
            }
            connection.output = Vec::new();
            connection.sent = 0;
            if connection.waiting {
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
                        return self.reply(token, &Answer::refusal(503));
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
                match parse_request(&connection.input) {
                    Parsed::Incomplete => {
                        if !connection.input.is_empty() {
                            connection.due.get_or_insert_with(|| Instant::now() + REQUEST_WAIT);
                        }
                    }
                    Parsed::Invalid(status) => {
                        connection.refuse(status, "");
                        continue;
                    }
                    Parsed::Complete(request, used) => {
                        connection.input.drain(..used);
                        connection.due = None;
                        self.handle(token, &request);
                        continue;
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
        match self.projects.get(&port).map(|project| project.vault.clone()) {
            Some(vault) => fault::guard(Context::Loop(vault), || work(self)),
            None => Some(work(self)),
        }
    }

    /// Writes `answer` to the connection of `token`, which the loop then sends.
    fn reply(&mut self, token: Token, answer: &Answer) {
        if let Some(dropped) = self.pending.settle(token, answer.status, Instant::now()) {
            if dropped {
                self.mark_record();
            }
            return;
        }
        let clicked = self.main_page.take_click(token).map(|click| {
            let form = |vault: &Path| normcase(vault.as_os_str());
            let served = self.projects.iter().find(|(_, project)| form(&project.vault) == form(&click.vault));
            click.answer(answer.status, served.map(|(&port, project)| (port, project.secret.as_str())))
        });
        let answer = clicked.as_ref().unwrap_or(answer);
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        connection.waiting = false;
        let keep = !connection.close_after;
        let body = answer.body.as_bytes();
        write_response(&mut connection.output, answer.status, answer.kind, &answer.headers, body, keep);
        // A socket with room to write brings the connection back.
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
    }

    fn handle(&mut self, token: Token, request: &Request) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let port = connection.port;
        connection.close_after = !request.keep_alive;
        let answer = self
            .guarded(port, |server| server.route(token, port, request))
            .unwrap_or_else(|| Some(Answer::refusal(500)));
        let Some(answer) = answer else {
            return;
        };
        if let Some(connection) = self.connections.get_mut(&token) {
            let keep = request.keep_alive && !answer.release;
            connection.close_after = !keep;
            let body = answer.body.as_bytes();
            write_response(&mut connection.output, answer.status, answer.kind, &answer.headers, body, keep);
        }
        if answer.release {
            self.release(port);
            // At once: the project the human stopped is not to be inherited.
            self.keep_record();
        }
    }

    /// The answer to `request` on `port`, None when a thread makes it or the
    /// connection is held open for a page.
    fn route(&mut self, token: Token, port: u16, request: &Request) -> Option<Answer> {
        let main = port == self.main_port;
        let is_local = matches!(request.hosts.as_slice(), [host] if names_port(host, "", port));
        if main && Home::owns(&request.path) {
            return self.take_main_page(token, request, is_local);
        }
        if !is_local {
            return Some(Answer::refusal(403));
        }
        if main {
            fault::inject::at_main_request(&request.path);
        }
        let secret = match self.projects.get(&port) {
            _ if main => self.secret.clone(),
            Some(project) => project.secret.clone(),
            None => return Some(Answer::refusal(404)),
        };
        Some(match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/ping") => self.ping(port, &secret, &request.query),
            ("POST", "/attach") if main => return self.attach(token, request),
            ("POST", "/handover") if main => self.ask_handover(request),
            ("POST", "/stop") if !main => self.stop(port, &secret, request),
            ("GET", path) if !main && path.starts_with("/r/") => return self.take_page(token, port, &secret, request),
            (_, "/ping") => Answer::refusal(405),
            (_, "/attach" | "/handover") if main => Answer::refusal(405),
            (_, "/stop") if !main => Answer::refusal(405),
            _ => Answer::refusal(404),
        })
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
                connection.page = Some(Page { folder: None });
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
                        self.reply(token, &answer);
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
                Act::Attach(token, _) if self.handover.is_some() => self.reply(token, &Answer::unreachable()),
                Act::Attach(token, vault) => self.queue_attach(token, vault),
            }
        }
    }

    /// `GET /r/<id>/<i>/<token>/events` and `GET /r/<id>/<token>/live?page=<page
    /// id>`: a page of the project on `port`, taken with the review's token. A
    /// stream is for a review that is not over; a live request is taken for any
    /// review.
    fn take_page(&mut self, token: Token, port: u16, secret: &str, request: &Request) -> Option<Answer> {
        let segments: Vec<&str> = request.path.split('/').collect();
        let (name, given, position) = match segments.as_slice() {
            ["", "r", name, given, "live"] => (name, given, None),
            ["", "r", name, position, given, "events"] => (name, given, Some(*position)),
            _ => return Some(Answer::refusal(404)),
        };
        let opens = |id: &String| proof::same(given.as_bytes(), proof::review_token(secret, id).as_bytes());
        let Some(id) = read_review_id(name).filter(opens) else {
            return Some(Answer::refusal(403));
        };
        fault::inject::at_loop(&id);
        if position.is_none() && !has_page_id(&request.query) {
            return Some(Answer::refusal(400));
        }
        let position = position.map(str::to_string);
        let Some(project) = self.projects.get_mut(&port) else {
            return Some(Answer::refusal(404));
        };
        if project.worker.unreachable {
            return Some(Answer::unreachable());
        }
        project.worker.push(Job::Page { token, id, position });
        if let Some(connection) = self.connections.get_mut(&token) {
            connection.waiting = true;
        }
        self.pump(port);
        None
    }

    /// Starts the next job of the project on `port`, if none runs.
    fn pump(&mut self, port: u16) {
        loop {
            let Some(project) = self.projects.get_mut(&port) else {
                return;
            };
            let start = Start {
                vault: &project.vault,
                review: project.review.as_ref(),
                port,
                table: &self.table,
                replies: &self.reply_sender,
                waker: &self.waker,
            };
            // A job that cannot be started is over, and the one after it is tried.
            match project.worker.start_next(&start) {
                Ok(()) => return,
                Err(Some(token)) => self.reply(token, &Answer::refusal(500)),
                Err(None) => {
                    project.clock.read(Instant::now(), self.times, None);
                }
            }
        }
    }

    /// Takes what the workers have done.
    fn take_replies(&mut self) {
        while let Ok((port, serial, done)) = self.replies.try_recv() {
            let Some(project) = self.projects.get_mut(&port) else {
                continue;
            };
            let Some((token, is_page)) = project.worker.finish(serial) else {
                continue;
            };
            if self.guarded(port, |server| server.take_done(port, token, is_page, done)).is_none()
                && let Some(token) = token
            {
                self.reply(token, &Answer::refusal(500));
            }
            self.pump(port);
        }
    }

    /// Applies what a job of the project on `port` found: `token` is the
    /// connection that waits for it, and `done` is None when it panicked.
    fn take_done(&mut self, port: u16, token: Option<Token>, is_page: bool, done: Option<Done>) {
        let Some(project) = self.projects.get_mut(&port) else {
            return;
        };
        let released = match done {
            Some(Done::Reading(open)) => project.clock.read(Instant::now(), self.times, Some(open)),
            Some(Done::Taken) => true,
            Some(Done::Page { found, is_stream }) => {
                if let Some(token) = token {
                    match found {
                        Ok((review, folder)) => self.hold_page(token, port, review, folder, is_stream),
                        Err(status) => self.reply(token, &Answer::refusal(status)),
                    }
                }
                false
            }
            None if is_page => {
                if let Some(token) = token {
                    self.reply(token, &Answer::refusal(500));
                }
                false
            }
            None => project.clock.read(Instant::now(), self.times, None),
        };
        if released {
            self.release(port);
        }
    }

    /// Answers the requests that wait on the project on `port`, whose read is
    /// over its limit.
    fn mark_unreachable(&mut self, port: u16) {
        let Some(project) = self.projects.get_mut(&port) else {
            return;
        };
        project.worker.unreachable = true;
        let waiting = project.worker.take_waiting();
        report_unreachable(project.vault.clone());
        for token in waiting {
            self.reply(token, &Answer::unreachable());
        }
    }

    /// Holds the connection of `token` open for a page of the project on `port`,
    /// watching the `review` folder and the `folder` of the page's document.
    fn hold_page(&mut self, token: Token, port: u16, review: PathBuf, folder: Option<PathBuf>, is_stream: bool) {
        let (Some(project), Some(connection)) = (self.projects.get_mut(&port), self.connections.get_mut(&token)) else {
            return;
        };
        if project.review.is_none() {
            self.folders.hold(&review);
            project.review = Some(review);
        }
        if let Some(folder) = &folder {
            self.folders.hold(folder);
        }
        project.clock.join();
        connection.waiting = false;
        connection.page = Some(Page { folder });
        if is_stream {
            write_stream_opening(&mut connection.output);
        }
        // Sends what was written and reads what arrived while the page waited,
        // the client's leaving included.
        self.watch_socket(token, Interest::READABLE | Interest::WRITABLE, true);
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
        fault::inject::at_timer(&project.vault);
        if project.clock.take_watch_end(now)
            && let Some(review) = project.review.take()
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
        let own = matches!(request.origins.as_slice(), [origin] if names_port(origin, "http://", port));
        let (Some(challenge), Some(given)) = (&request.challenge, &request.proof) else {
            return false;
        };
        own && is_word_of_a_call(challenge.as_bytes())
            && proof::same(given.as_bytes(), proof::call_proof(secret, name, port, challenge, &request.body).as_bytes())
            && self.challenges.spend(port, challenge)
    }

    /// Queues the attach of `{"vault"}`.
    fn attach(&mut self, token: Token, request: &Request) -> Option<Answer> {
        let secret = self.secret.clone();
        if request.body.len() > ATTACH_BODY || !self.is_proved(self.main_port, &secret, "attach", request) {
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
            self.reply(token, &answer);
        }
    }

    fn ask_handover(&mut self, request: &Request) -> Answer {
        let secret = self.secret.clone();
        if request.body.len() > STOP_BODY || !self.is_proved(self.main_port, &secret, "handover", request) {
            return Answer::refusal(403);
        }
        if self.handover.is_none() {
            self.handover = Some(Instant::now() + HANDOVER_WAIT);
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
            listed.push((from_os(project.vault.as_os_str()), port));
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
            || self.connections.values().any(|held| held.waiting || (held.page.is_none() && held.has_unsent()))
    }

    /// Names the projects in the machine record and releases them all. A
    /// connection of a project is closed with no answer, which its client takes
    /// as a reason to connect again, to the successor.
    fn hand_over(&mut self) {
        self.keep_record();
        let ports: Vec<u16> = self.projects.keys().copied().collect();
        for port in ports {
            let queued: Vec<Token> =
                self.listeners.iter().filter(|(_, held)| held.port == port).map(|(&token, _)| token).collect();
            for token in queued {
                self.accept(token);
            }
            let unanswered: Vec<Token> = self
                .connections
                .iter()
                .filter(|(_, held)| held.port == port && !held.has_unsent())
                .map(|(&token, _)| token)
                .collect();
            for token in unanswered {
                self.close(token);
            }
            self.release(port);
        }
    }

    fn stop(&mut self, port: u16, secret: &str, request: &Request) -> Answer {
        if request.body.len() > STOP_BODY || !self.is_proved(port, secret, "stop", request) {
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
        for token in project.worker.take_waiting() {
            let body = "the project was released".to_string();
            self.reply(token, &Answer { body, ..Answer::refusal(503) });
        }
        // With the project gone, the end of a page starts no timer.
        let pages: Vec<Token> = self
            .connections
            .iter()
            .filter(|(_, connection)| connection.port == port && connection.page.is_some())
            .map(|(&token, _)| token)
            .collect();
        for token in pages {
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
        self.retire(|connection| connection.port == port, "the project was released");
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
        let project = Served { key, secret, vault, review: None, clock: Clock::default(), worker: Worker::default() };
        self.projects.insert(port, project);
        self.used = true;
        self.drop_pending(&from_os(self.projects[&port].vault.as_os_str()));
        self.mark_record();
        fault::inject::at_serve(&self.projects[&port].vault);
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
                        Some(port) if self.projects.get(&port).is_some_and(|project| project.worker.unreachable) => {
                            Answer::unreachable()
                        }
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
            self.reply(token, &answer);
            self.start_attaches();
        }
    }

    /// Does what is due, and returns how long the loop may sleep: forever when
    /// nothing is pending.
    fn run_due(&mut self) -> Option<Duration> {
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
                    && let Some(review) = project.review.take()
                {
                    self.folders.release(&review);
                }
                project.clock.read(now, self.times, None);
            }
        }
        self.folders.retry(now, |_, _| {});
        let stalled: Vec<u16> = self
            .projects
            .iter()
            .filter(|(_, project)| project.worker.time_left().is_some_and(|left| left.is_zero()))
            .map(|(&port, _)| port)
            .collect();
        for port in stalled {
            self.mark_unreachable(port);
        }
        let silent = self.attaches.give_up(now);
        if !silent.is_empty() {
            for (token, vault) in silent {
                report_unreachable(PathBuf::from(to_os(&vault)));
                self.reply(token, &Answer::unreachable());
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
            if self.handover.is_some_and(|by| by <= now || !self.is_answering()) {
                // Ends whatever is still being attached, whose client sends it
                // again to the successor.
                self.hand_over();
                self.end(now);
            } else if self.used
                && self.projects.is_empty()
                && !self.attaches.is_waiting()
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
        let reads = self.projects.values().filter_map(|project| project.worker.time_left()).map(|left| now + left);
        // An attach that has added its project answers by itself.
        let attach = self.attaches.time_left(now).map(|left| now + left);
        let due = dues
            .chain(timers)
            .chain(reads)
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

    fn has_ended(&self) -> bool {
        self.end_by.is_some_and(|by| self.connections.is_empty() || by <= Instant::now())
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
                WAKE => server.folders.take_changes(|_, _| {}),
                token if server.listeners.contains_key(&token) => server.accept(token),
                token => server.drive(token),
            }
        }
    }
}
