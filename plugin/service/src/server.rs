//! The HTTP server: one loop on `mio` for every socket, which sleeps until a
//! socket, a thread or a timer has something for it. The main port takes
//! `/attach`, and each attached project is served on a port of its own, with a
//! secret of its own. An attach runs on a thread of its own, so that a long
//! wait of one project holds up nothing else.
//!
//! A page is an event stream or a live request held open. While a project has
//! one, its review folder is watched, and so is the folder of each page's
//! document. The review folder stays watched for the watch time after the last
//! page left. A project is released by `/stop` on its port, and when its release
//! time passes with no page and no open review. Once a proved attach has
//! arrived, the process ends as soon as it serves no project and no attach
//! waits.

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

use crate::http::{Parsed, Request, parse_request, write_response, write_stream_opening};
use crate::project::{Attached, Attacher, Outcome, Table, open_listener};
use crate::proof::{self, Challenges};
use crate::pypath::Resolver;
use crate::pyvalue::{self, Value};
use crate::records;
use crate::timers::{Clock, Open, Times};
use crate::waiting::{NoPage, Project};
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
/// The longest a connection may take to send a whole request.
const REQUEST_WAIT: Duration = Duration::from_secs(30);
/// The largest body of a `/stop` and of an `/attach`.
const STOP_BODY: usize = 4096;
const ATTACH_BODY: usize = 64 * 1024;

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
}

/// What an open page holds beside its connection.
struct Page {
    /// The watched folder of its document.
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
        write_response(&mut self.output, status, "text/plain", reason.as_bytes(), false);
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

struct Answer {
    status: u16,
    kind: &'static str,
    body: String,
    /// The project of the port is released once the answer is made.
    release: bool,
}

impl Answer {
    fn refusal(status: u16) -> Self {
        Self { status, kind: "text/plain", body: String::new(), release: false }
    }

    fn json(body: String) -> Self {
        Self { status: 200, kind: "application/json", body, release: false }
    }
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
fn read_review_id(name: &str) -> Option<String> {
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

/// The open reviews of the project at `vault`, read from its files.
fn read_open(vault: &Path) -> Open {
    let (reviews, last_aged) = Project::open(vault).list_open();
    Open::of(&reviews, last_aged)
}

/// Whether `name` is one of the two names of `port`, after `scheme`.
fn names_port(name: &str, scheme: &str, port: u16) -> bool {
    ["127.0.0.1", "localhost"].iter().any(|host| name.eq_ignore_ascii_case(&format!("{scheme}{host}:{port}")))
}

/// Starts the thread that builds the waiting list of the project at `vault`:
/// each token sent to it comes back through `replies` with the list as JSON,
/// and `waker` wakes the loop.
#[allow(dead_code)]
fn start_lister(vault: PathBuf, replies: Sender<(Token, String)>, waker: Arc<Waker>) -> io::Result<Sender<Token>> {
    let (jobs, queue) = channel();
    thread::Builder::new().name("waiting".into()).stack_size(512 * 1024).spawn(move || {
        let mut project = Project::open(&vault);
        for token in queue {
            if replies.send((token, project.format_waiting())).is_err() {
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
    /// The machine secret, which opens `/attach`.
    secret: String,
    challenges: Challenges,
    table: Table,
    jobs: Sender<(Token, String)>,
    outcomes: Receiver<(Token, String, Outcome)>,
    /// The attaches not yet answered.
    attaching: usize,
    /// Whether a proved attach arrived, from which on a process with no project
    /// ends.
    used: bool,
    times: Times,
    folders: Folders,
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
                        eprintln!("compass-review-service: register: {error}");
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
                    eprintln!("compass-review-service: accept: {error}");
                    self.retry.push(from);
                    self.retry_at = Some(Instant::now() + ACCEPT_RETRY);
                    return;
                }
            }
        }
    }

    fn close(&mut self, token: Token) {
        if let Some(mut connection) = self.connections.remove(&token) {
            let _ = self.poll.registry().deregister(&mut connection.stream);
            if let Some(page) = connection.page {
                self.page_left(connection.port, page);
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
                eprintln!("compass-review-service: register: {error}");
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
                return self.watch_socket(token, Interest::READABLE, false);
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

    fn handle(&mut self, token: Token, request: &Request) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let port = connection.port;
        connection.close_after = !request.keep_alive;
        let Some(answer) = self.route(token, port, request) else {
            return;
        };
        if let Some(connection) = self.connections.get_mut(&token) {
            let keep = request.keep_alive && !answer.release;
            connection.close_after = !keep;
            write_response(&mut connection.output, answer.status, answer.kind, answer.body.as_bytes(), keep);
        }
        if answer.release {
            self.release(port);
        }
    }

    /// The answer to `request` on `port`, None when a thread makes it or the
    /// connection is held open for a page.
    fn route(&mut self, token: Token, port: u16, request: &Request) -> Option<Answer> {
        if !matches!(request.hosts.as_slice(), [host] if names_port(host, "", port)) {
            return Some(Answer::refusal(403));
        }
        let main = port == self.main_port;
        let secret = match self.projects.get(&port) {
            _ if main => self.secret.clone(),
            Some(project) => project.secret.clone(),
            None => return Some(Answer::refusal(404)),
        };
        Some(match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/ping") => self.ping(port, &secret, &request.query),
            ("POST", "/attach") if main => return self.attach(token, request),
            ("POST", "/stop") if !main => self.stop(port, &secret, request),
            ("GET", path) if !main && path.starts_with("/r/") => return self.take_page(token, port, &secret, request),
            (_, "/ping") => Answer::refusal(405),
            (_, "/attach") if main => Answer::refusal(405),
            (_, "/stop") if !main => Answer::refusal(405),
            _ => Answer::refusal(404),
        })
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
        let folder = match position {
            None if has_page_id(&request.query) => None,
            None => return Some(Answer::refusal(400)),
            Some(position) => {
                let Some(project) = self.projects.get(&port) else {
                    return Some(Answer::refusal(404));
                };
                match Project::open(&project.vault).open_page(&id, position) {
                    Ok(folder) => folder,
                    Err(NoPage::Over) => return Some(Answer::refusal(410)),
                    Err(NoPage::NotANumber) => return Some(Answer::refusal(400)),
                    Err(NoPage::Unknown | NoPage::NotListed) => return Some(Answer::refusal(404)),
                }
            }
        };
        self.hold_page(token, port, folder, position.is_some());
        None
    }

    /// Holds the connection of `token` open for a page of the project on `port`,
    /// watching the review folder and the `folder` of the page's document.
    fn hold_page(&mut self, token: Token, port: u16, folder: Option<PathBuf>, is_stream: bool) {
        let (Some(project), Some(connection)) = (self.projects.get_mut(&port), self.connections.get_mut(&token)) else {
            return;
        };
        if project.review.is_none() {
            let written = project.vault.join("tmp").join("review");
            let review = Resolver::default().real(&written);
            self.folders.hold(&review);
            project.review = Some(review);
        }
        if let Some(folder) = &folder {
            self.folders.hold(folder);
        }
        project.clock.join();
        connection.page = Some(Page { folder });
        if is_stream {
            write_stream_opening(&mut connection.output);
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

    /// Starts the release time of the project on `port` anew, if it has no page.
    fn start_release(&mut self, port: u16) {
        if let Some(project) = self.projects.get_mut(&port)
            && project.clock.has_no_page()
        {
            let open = read_open(&project.vault);
            project.clock.start_release(Instant::now(), self.times, open);
        }
    }

    /// Does what the timers of the project on `port` are due to do.
    fn run_timers(&mut self, port: u16, now: Instant) {
        let Some(project) = self.projects.get_mut(&port) else {
            return;
        };
        if project.clock.take_watch_end(now)
            && let Some(review) = project.review.take()
        {
            self.folders.release(&review);
        }
        if project.clock.needs_reading(now) {
            let open = read_open(&project.vault);
            if project.clock.expire(now, self.times, open) {
                self.release(port);
            }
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

    /// Hands `{"vault"}` to the attaching thread.
    fn attach(&mut self, token: Token, request: &Request) -> Option<Answer> {
        let secret = self.secret.clone();
        if request.body.len() > ATTACH_BODY || !self.is_proved(self.main_port, &secret, "attach", request) {
            return Some(Answer::refusal(403));
        }
        self.used = true;
        let body = std::str::from_utf8(&request.body).ok().and_then(pyvalue::loads);
        let Some(vault) = body.as_ref().and_then(|body| body.get("vault")).and_then(Value::as_str) else {
            return Some(Answer::refusal(400));
        };
        if self.jobs.send((token, vault.to_string())).is_err() {
            return Some(Answer::refusal(500));
        }
        self.attaching += 1;
        if let Some(connection) = self.connections.get_mut(&token) {
            connection.waiting = true;
        }
        None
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
        let Some(project) = self.projects.remove(&port) else {
            return;
        };
        self.table.lock().remove(&project.key);
        if let Some(review) = &project.review {
            self.folders.release(review);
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

    /// Serves a project that was just attached, and returns the status of the
    /// attach.
    fn serve(&mut self, attached: Attached) -> u16 {
        let Attached { key, vault, port, secret, listener } = attached;
        let token = self.token();
        if let Err(error) = self.listen(token, port, listener) {
            eprintln!("compass-review-service: register: {error}");
            self.table.lock().remove(&key);
            return 500;
        }
        self.projects.insert(port, Served { key, secret, vault, review: None, clock: Clock::default() });
        self.start_release(port);
        200
    }

    /// Answers the attaches that the thread has done.
    fn take_outcomes(&mut self) {
        while let Ok((token, vault, outcome)) = self.outcomes.try_recv() {
            let status = match outcome {
                Outcome::Attached(attached) => self.serve(attached),
                Outcome::Known(key) => {
                    let port = self.table.lock().get(&key).map(|held| held.port);
                    match port {
                        Some(port) => {
                            self.start_release(port);
                            200
                        }
                        // The project was released meanwhile, so it is attached anew.
                        None if self.jobs.send((token, vault)).is_ok() => continue,
                        None => 500,
                    }
                }
                Outcome::Refused(status) => status,
            };
            self.attaching -= 1;
            if let Some(connection) = self.connections.get_mut(&token) {
                connection.waiting = false;
                let keep = !connection.close_after;
                let (kind, body): (_, &[u8]) = match status {
                    200 => ("application/json", br#"{"attached": true}"#),
                    _ => ("text/plain", b""),
                };
                write_response(&mut connection.output, status, kind, body, keep);
                self.drive(token);
            }
        }
    }

    /// Does what is due, and returns how long the loop may sleep: forever when
    /// nothing is pending.
    fn run_due(&mut self) -> Option<Duration> {
        let now = Instant::now();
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
            self.run_timers(port, now);
        }
        self.folders.retry(now);
        if self.end_by.is_none() && self.used && self.projects.is_empty() && self.attaching == 0 {
            self.end_by = Some(now + END_WAIT);
            // The connections the main port still holds are taken, so that their
            // requests are answered.
            self.accept(MAIN);
            self.unlisten(self.main_port);
            self.retire(|_| true, "the service is ending");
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
        let due = dues.chain(timers).chain(self.folders.next_retry()).chain(self.retry_at).chain(self.end_by).min();
        due.map(|at| at.saturating_duration_since(now))
    }

    fn has_ended(&self) -> bool {
        self.end_by.is_some_and(|by| self.connections.is_empty() || by <= Instant::now())
    }
}

/// The channel of the vaults to attach, and the channel of their outcomes.
type Attaching = (Sender<(Token, String)>, Receiver<(Token, String, Outcome)>);

/// Starts the thread that attaches each vault sent to it: the outcome comes back
/// with its token and vault, and `waker` wakes the loop.
fn start_attacher(attacher: Attacher, waker: Arc<Waker>) -> io::Result<Attaching> {
    let (jobs, queue) = channel::<(Token, String)>();
    let (replies, outcomes) = channel();
    thread::Builder::new().name("attach".into()).stack_size(512 * 1024).spawn(move || {
        for (token, vault) in queue {
            let outcome = attacher.attach(&vault);
            if replies.send((token, vault, outcome)).is_err() {
                return;
            }
            let _ = waker.wake();
        }
    })?;
    Ok((jobs, outcomes))
}

/// Serves until a proved attach has arrived and neither a project nor an attach
/// is left, or the process is ended.
pub fn run(options: Options) -> io::Result<()> {
    let home = std::path::absolute(&options.home)?;
    env::set_current_dir(&home)?;
    let poll = Poll::new()?;
    let waker = Arc::new(Waker::new(poll.registry(), WAKE)?);
    let socket = open_listener(options.port)?;
    let table = Table::default();
    let attacher = Attacher { home: home.clone(), first_port: options.first_port, table: table.clone() };
    let (jobs, outcomes) = start_attacher(attacher, Arc::clone(&waker))?;
    let mut server = Server {
        poll,
        listeners: HashMap::new(),
        projects: HashMap::new(),
        connections: HashMap::new(),
        next_token: WAKE.0 + 1,
        retry: Vec::new(),
        retry_at: None,
        main_port: options.port,
        secret: proof::new_secret()?,
        challenges: Challenges::new()?,
        table,
        jobs,
        outcomes,
        attaching: 0,
        used: false,
        times: options.times,
        folders: Folders::new(waker),
        end_by: None,
    };
    server.listen(MAIN, options.port, socket)?;
    records::write_machine_record(&home, options.port, &server.secret, &options.stamp)?;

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
                WAKE => {
                    server.take_outcomes();
                    server.folders.take_changes();
                }
                token if server.listeners.contains_key(&token) => server.accept(token),
                token => server.drive(token),
            }
        }
    }
}
