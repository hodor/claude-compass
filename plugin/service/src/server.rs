//! The HTTP server: one loop on `mio` for every socket, which sleeps until a
//! socket or a timer has something for it. `start_lister` gives a project's
//! waiting list a thread of its own, so that a long reading of one project
//! holds up nothing else.

use std::collections::HashMap;
use std::env;
use std::io::{self, Read, Write};
use std::net::{Ipv4Addr, Shutdown, SocketAddr};
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::mpsc::{Sender, channel};
use std::thread;
use std::time::{Duration, Instant};

use mio::net::{TcpListener, TcpStream};
use mio::{Events, Interest, Poll, Token, Waker};

use crate::http::{Parsed, Request, parse_request, write_response};
use crate::waiting::Project;

const LISTENER: Token = Token(0);
/// Reads and requests one connection is served before the others get a turn.
const TURN: u32 = 32;
const ACCEPT_RETRY: Duration = Duration::from_secs(1);

pub struct Options {
    pub home: PathBuf,
    pub port: u16,
}

struct Connection {
    stream: TcpStream,
    input: Vec<u8>,
    output: Vec<u8>,
    sent: usize,
    close_after: bool,
    /// The request was refused unread: the rest of it is read and dropped, so
    /// that closing does not reset the connection before the answer arrives.
    refused: bool,
    interest: Interest,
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
    listener: TcpListener,
    /// The values of `Host` that name this port.
    hosts: [String; 2],
    connections: HashMap<Token, Connection>,
    next_token: usize,
    /// When to accept again after the system refused a connection.
    accept_at: Option<Instant>,
}

impl Server {
    fn accept(&mut self) {
        loop {
            match self.listener.accept() {
                Ok((mut stream, _)) => {
                    let token = Token(self.next_token);
                    self.next_token += 1;
                    let _ = stream.set_nodelay(true);
                    if let Err(error) = self.poll.registry().register(&mut stream, token, Interest::READABLE) {
                        eprintln!("compass-review-service: register: {error}");
                        continue;
                    }
                    let connection = Connection {
                        stream,
                        input: Vec::new(),
                        output: Vec::new(),
                        sent: 0,
                        close_after: false,
                        refused: false,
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
                    self.accept_at = Some(Instant::now() + ACCEPT_RETRY);
                    return;
                }
            }
        }
    }

    fn close(&mut self, token: Token) {
        if let Some(mut connection) = self.connections.remove(&token) {
            let _ = self.poll.registry().deregister(&mut connection.stream);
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
            while connection.sent < connection.output.len() {
                match connection.stream.write(&connection.output[connection.sent..]) {
                    Ok(0) => return self.close(token),
                    Ok(n) => connection.sent += n,
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
                    Err(_) => return self.close(token),
                }
            }
            if connection.sent < connection.output.len() {
                return self.watch_socket(token, Interest::WRITABLE, false);
            }
            connection.output = Vec::new();
            connection.sent = 0;
            if connection.close_after {
                if !connection.refused {
                    return self.close(token);
                }
                let _ = connection.stream.shutdown(Shutdown::Write);
            } else {
                match parse_request(&connection.input) {
                    Parsed::Incomplete => {}
                    Parsed::Invalid(status) => {
                        write_response(&mut connection.output, status, "text/plain", b"", false);
                        connection.input = Vec::new();
                        connection.close_after = true;
                        connection.refused = true;
                        continue;
                    }
                    Parsed::Complete(request, used) => {
                        connection.input.drain(..used);
                        self.handle(token, request);
                        continue;
                    }
                }
            }
            match connection.stream.read(&mut chunk) {
                Ok(0) => return self.close(token),
                // What follows a refused request is dropped.
                Ok(n) if !connection.refused => connection.input.extend_from_slice(&chunk[..n]),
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

    fn handle(&mut self, token: Token, request: Request) {
        let Some(connection) = self.connections.get_mut(&token) else {
            return;
        };
        let keep = request.keep_alive;
        connection.close_after = !keep;
        let out = &mut connection.output;
        if !matches!(request.hosts.as_slice(), [host] if self.hosts.contains(host)) {
            return write_response(out, 403, "text/plain", b"", keep);
        }
        match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/ping") => {
                write_response(out, 200, "application/json", br#"{"service": "compass-review"}"#, keep);
            }
            (_, "/ping") => write_response(out, 405, "text/plain", b"", keep),
            _ => write_response(out, 404, "text/plain", b"", keep),
        }
    }

    /// Does what is due, and returns how long the loop may sleep: forever when
    /// nothing is pending.
    fn run_due(&mut self) -> Option<Duration> {
        if self.accept_at.is_some_and(|at| at <= Instant::now()) {
            self.accept_at = None;
            self.accept();
        }
        self.accept_at.map(|at| at.saturating_duration_since(Instant::now()))
    }
}

/// Serves until the process is ended; returns only on a failure.
pub fn run(options: Options) -> io::Result<()> {
    env::set_current_dir(&options.home)?;
    let poll = Poll::new()?;
    let mut listener = TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, options.port)))?;
    poll.registry().register(&mut listener, LISTENER, Interest::READABLE)?;
    let mut server = Server {
        poll,
        listener,
        hosts: [format!("127.0.0.1:{}", options.port), format!("localhost:{}", options.port)],
        connections: HashMap::new(),
        next_token: LISTENER.0 + 1,
        accept_at: None,
    };

    let mut events = Events::with_capacity(128);
    loop {
        let timeout = server.run_due();
        if let Err(error) = server.poll.poll(&mut events, timeout) {
            if error.kind() == io::ErrorKind::Interrupted {
                continue;
            }
            return Err(error);
        }
        for event in events.iter() {
            match event.token() {
                LISTENER => server.accept(),
                token => server.drive(token),
            }
        }
    }
}
