//! Reads that serve one connection and run beside the worker of a project, each
//! on a thread of its own: the next part of a file that is being sent, and the
//! words of the page that `reload` makes. A slow read of the project holds up
//! none of them, and one that is slow itself ends its own connection alone.

use std::path::PathBuf;
use std::sync::Arc;
use std::sync::mpsc::Sender;
use std::time::Duration;

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::project::{Done, Reply, STACK, next_serial};

/// The most reads of one file over their limit when another of it starts.
const STALLED: usize = 8;

/// Whom a read is for.
pub struct For {
    /// The file it reads.
    pub path: PathBuf,
    pub port: u16,
    pub token: Token,
    /// The longest the read may take.
    pub limit: Duration,
}

struct Reading {
    serial: u64,
    path: PathBuf,
    port: u16,
    /// The connection that waits for it, if one still does.
    token: Option<Token>,
    limit: Duration,
    progress: Arc<Progress>,
}

#[derive(Default)]
pub struct Apart(Vec<Reading>);

impl Apart {
    /// Runs `read` for `whom`, a panic of it told as `context` says. False when
    /// it cannot be started, or too many reads of its file are stuck.
    pub fn start(
        &mut self,
        whom: For,
        context: Context,
        read: Box<dyn FnOnce() -> Done + Send>,
        replies: &Sender<Reply>,
        waker: &Arc<Waker>,
    ) -> bool {
        let For { path, port, token, limit } = whom;
        let is_stalled = |held: &&Reading| held.path == path && held.time_left().is_zero();
        if self.0.iter().filter(is_stalled).count() >= STALLED {
            return false;
        }
        let (serial, progress) = (next_serial(), Arc::new(Progress::default()));
        let (replies, waker, held) = (replies.clone(), Arc::clone(waker), Arc::clone(&progress));
        let spawned = fault::spawn(
            "apart",
            STACK,
            Box::new(move || {
                fault::follow(held);
                let done = fault::guard(context, read);
                let _ = replies.send(Reply { port, serial, done, memory: None, wakes: false });
                let _ = waker.wake();
            }),
        );
        match spawned {
            Ok(_) => self.0.push(Reading { serial, path, port, token: Some(token), limit, progress }),
            Err(error) => fault::report(&format!("apart: {error}")),
        }
        self.0.last().is_some_and(|last| last.serial == serial)
    }

    /// Takes the end of read `serial`: the connection that still waits for it.
    /// None for a job that runs elsewhere.
    pub fn finish(&mut self, serial: u64) -> Option<Option<Token>> {
        let at = self.0.iter().position(|reading| reading.serial == serial)?;
        Some(self.0.remove(at).token)
    }

    /// How long until a read that a connection waits for is over its limit.
    pub fn time_left(&self) -> Option<Duration> {
        self.0.iter().filter(|reading| reading.token.is_some()).map(Reading::time_left).min()
    }

    /// Takes the connections whose read is over its limit.
    pub fn take_stalled(&mut self) -> Vec<Token> {
        let over = self.0.iter_mut().filter(|reading| reading.time_left().is_zero());
        over.filter_map(|reading| reading.token.take()).collect()
    }

    /// Takes the connections that wait for a read of the project on `port`.
    pub fn take_waiting(&mut self, port: u16) -> Vec<Token> {
        self.0.iter_mut().filter(|reading| reading.port == port).filter_map(|reading| reading.token.take()).collect()
    }
}

impl Reading {
    fn time_left(&self) -> Duration {
        self.limit.saturating_sub(self.progress.read_time())
    }
}
