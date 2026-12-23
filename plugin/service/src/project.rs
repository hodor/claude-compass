//! The projects the service serves, each with a port and a secret of its own,
//! and the attach that adds one. An attach reads and writes the project's
//! files and can wait on another process, so it runs away from the server loop.
//! It keeps no handle on the project's folder.

use std::collections::{HashMap, HashSet};
use std::ffi::OsString;
use std::fs;
use std::io;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::{Duration, Instant};

use crate::pypath::{Resolver, plain};
use crate::pyvalue::{from_os, to_os};
use crate::{proof, records};

/// The ports searched from the first one, as `PORT_TRIES` of `reviewserve.py`.
const PORT_TRIES: u16 = 200;
/// How long an attach waits for its project's own port, which the closing
/// connections of a service before it can hold for a moment.
const HELD_PORT: Duration = Duration::from_secs(2);

/// What the attached project keeps: its port and its secret.
pub struct Held {
    pub port: u16,
    pub secret: String,
}

/// The attached projects, by the form that every spelling of a vault shares.
#[derive(Clone, Default)]
pub struct Table(Arc<Mutex<HashMap<OsString, Held>>>);

impl Table {
    pub fn lock(&self) -> MutexGuard<'_, HashMap<OsString, Held>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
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
    pub fn attach(&self, vault: &str) -> Outcome {
        let written = PathBuf::from(to_os(vault));
        let Some(folder) = written.is_absolute().then(|| resolve(&written)).flatten() else {
            return Outcome::Refused(404);
        };
        let key = Resolver::default().key(&folder);
        let known = self.table.lock().get(&key).map(|held| (held.port, held.secret.clone()));
        if let Some((port, secret)) = known {
            // A `serve.json` that is gone or names anything else is written again.
            if !records::read_info(&folder).names(port, &secret)
                && let Err(error) = records::write_info(&folder, port, &secret)
            {
                return refuse("serve.json", &error);
            }
            return Outcome::Known(key);
        }
        match self.add(&folder) {
            Ok((port, secret, listener)) => {
                self.table.lock().insert(key.clone(), Held { port, secret: secret.clone() });
                Outcome::Attached(Attached { key, vault: folder, port, secret, listener })
            }
            Err(error) => refuse("attach", &error),
        }
    }

    /// Binds the port of the project at `folder` and writes its `serve.json`
    /// and its entry of the port record.
    fn add(&self, folder: &Path) -> io::Result<(u16, String, TcpListener)> {
        let info = records::read_info(folder);
        // A copied project folder brings the `serve.json` of its source, which
        // names the port and the secret the source is served with. The copy is
        // given a secret of its own.
        let source = info.port;
        let copied = |secret: &String| {
            self.table.lock().values().any(|held| Some(held.port) == source && held.secret == *secret)
        };
        let secret = match info.secret.filter(|secret| !copied(secret)) {
            Some(secret) => secret,
            None => proof::new_secret()?,
        };
        let name = from_os(folder.as_os_str());
        let kept = records::kept_ports(&self.home);
        let own = info.port.or_else(|| kept.iter().find(|(vault, _)| *vault == name).map(|&(_, port)| port));
        let others: HashSet<u16> = kept.iter().filter(|(vault, _)| *vault != name).map(|&(_, port)| port).collect();
        let (port, listener) = self.take_port(own, &others)?;
        records::write_info(folder, port, &secret)?;
        // A record that cannot be written costs only the reservation.
        if let Err(error) = records::reserve_port(&self.home, &name, port) {
            eprintln!("compass-review-service: port record: {error}");
        }
        Ok((port, secret, listener))
    }

    /// `own`, else the first free port from the first one, those kept for
    /// `others` tried last.
    fn take_port(&self, own: Option<u16>, others: &HashSet<u16>) -> io::Result<(u16, TcpListener)> {
        let served = |port: u16| self.table.lock().values().any(|held| held.port == port);
        if let Some(port) = own.filter(|&port| !served(port)) {
            let deadline = Instant::now() + HELD_PORT;
            loop {
                match open_listener(port) {
                    Ok(listener) => return Ok((port, listener)),
                    Err(_) if Instant::now() < deadline => thread::sleep(Duration::from_millis(200)),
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

fn refuse(what: &str, error: &io::Error) -> Outcome {
    eprintln!("compass-review-service: {what}: {error}");
    Outcome::Refused(500)
}

/// The folder at `path` as `str(Path(path).resolve())` of Python names it, None
/// when there is no folder.
fn resolve(path: &Path) -> Option<PathBuf> {
    let found = fs::canonicalize(path).ok().filter(|found| found.is_dir())?;
    Some(match found.to_str().and_then(|text| text.strip_prefix(r"\\?\UNC\")) {
        Some(share) => PathBuf::from(format!(r"\\{share}")),
        None => plain(found),
    })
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
