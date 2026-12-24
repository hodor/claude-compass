//! Reads that serve one connection and run beside the worker of a project, each
//! on a thread of its own: the next part of a file that is being sent, and the
//! words of the page that `reload` makes. A slow read of the project holds up
//! none of them, and one that is slow itself ends its own connection alone.

use std::sync::Arc;
use std::sync::mpsc::Sender;
use std::time::Duration;

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::project::{Done, Reply, STACK, next_serial};

/// The most reads over their limit that a project may have when another starts.
const STALLED: usize = 8;

/// Whom a read is for.
#[derive(Clone, Copy)]
pub struct For {
    pub port: u16,
    pub token: Token,
    /// The longest the read may take.
    pub limit: Duration,
}

struct Reading {
    serial: u64,
    /// The port of its project, None once that was released.
    port: Option<u16>,
    /// The connection that waits for it, if one still does.
    token: Option<Token>,
    limit: Duration,
    progress: Arc<Progress>,
}

#[derive(Default)]
pub struct Apart(Vec<Reading>);

impl Apart {
    /// Runs `read` for `whom`, a panic of it told as `context` says. False when
    /// it cannot be started, or too many reads of the project are stuck.
    pub fn start(
        &mut self,
        whom: For,
        context: Context,
        read: Box<dyn FnOnce() -> Done + Send>,
        replies: &Sender<Reply>,
        waker: &Arc<Waker>,
    ) -> bool {
        let For { port, token, limit } = whom;
        let is_stalled = |held: &&Reading| held.port == Some(port) && held.time_left().is_zero();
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
            Ok(_) => self.0.push(Reading { serial, port: Some(port), token: Some(token), limit, progress }),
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

    /// Lets go of the reads of the project on `port`, which is released, and
    /// takes the connections that wait for one.
    pub fn release(&mut self, port: u16) -> Vec<Token> {
        let own = self.0.iter_mut().filter(|reading| reading.port == Some(port));
        own.filter_map(|reading| {
            reading.port = None;
            reading.token.take()
        })
        .collect()
    }
}

impl Reading {
    fn time_left(&self) -> Duration {
        self.limit.saturating_sub(self.progress.read_time())
    }
}
