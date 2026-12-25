//! Reads that serve one connection and run beside the worker of a project, each
//! on a thread of its own: the next part of a file that is being sent, and the
//! words of the page that `reload` makes. A slow read of the project holds up
//! none of them, and one that is slow itself ends its own connection alone. The
//! parts have a bounded number of threads: past it one waits for its turn, for
//! as long as a read may take, and the time of its own read starts after that.

use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::mpsc::Sender;
use std::time::{Duration, Instant};

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::project::{Done, Reply, STACK, next_serial};

/// The most reads of one file over their limit when another of it starts.
const STALLED: usize = 8;
/// The most parts of files read at once, and the most of one project, so that
/// one whose disk hangs leaves threads to the others.
const MOST: usize = 48;
const SHARE: usize = 16;

/// Whom a read is for.
pub struct For {
    /// The file of the project it reads, None for the words of the service.
    pub path: Option<PathBuf>,
    pub port: u16,
    pub token: Token,
    /// The longest the read may take, and the longest it may wait for its turn.
    pub limit: Duration,
}

pub type Read = Box<dyn FnOnce() -> Done + Send>;

struct Reading {
    serial: u64,
    path: Option<PathBuf>,
    /// The port of its project, None once that was released.
    port: Option<u16>,
    /// The connection that waits for it, if one still does.
    token: Option<Token>,
    limit: Duration,
    progress: Arc<Progress>,
}

/// A part that waits for its turn.
struct Waiting {
    whom: For,
    context: Context,
    read: Read,
    since: Instant,
}

#[derive(Default)]
pub struct Apart {
    running: Vec<Reading>,
    queue: VecDeque<Waiting>,
}

impl Apart {
    /// Runs `read` for `whom`, a panic of it told as `context` says, once it is
    /// its turn. False when it cannot be started, or too many reads of its file
    /// are stuck.
    pub fn start(
        &mut self,
        whom: For,
        context: Context,
        read: Read,
        replies: &Sender<Reply>,
        waker: &Arc<Waker>,
    ) -> bool {
        let is_stalled = |held: &&Reading| held.path == whom.path && held.time_left().is_zero();
        if self.running.iter().filter(is_stalled).count() >= STALLED {
            return false;
        }
        if !self.has_room(&whom) {
            self.queue.push_back(Waiting { whom, context, read, since: Instant::now() });
            return true;
        }
        self.run(whom, context, read, replies, waker)
    }

    /// Starts the parts whose turn it is; the connections of those that cannot be
    /// started.
    pub fn start_waiting(&mut self, replies: &Sender<Reply>, waker: &Arc<Waker>) -> Vec<Token> {
        let mut failed = Vec::new();
        while let Some(at) = self.queue.iter().position(|waiting| self.has_room(&waiting.whom)) {
            let Some(Waiting { whom, context, read, .. }) = self.queue.remove(at) else {
                break;
            };
            let token = whom.token;
            if !self.run(whom, context, read, replies, waker) {
                failed.push(token);
            }
        }
        failed
    }

    fn has_room(&self, whom: &For) -> bool {
        let parts = || self.running.iter().filter(|held| held.path.is_some());
        whom.path.is_none()
            || (parts().count() < MOST && parts().filter(|held| held.port == Some(whom.port)).count() < SHARE)
    }

    fn run(&mut self, whom: For, context: Context, read: Read, replies: &Sender<Reply>, waker: &Arc<Waker>) -> bool {
        let For { path, port, token, limit } = whom;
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
        if let Err(error) = &spawned {
            fault::report(&format!("apart: {error}"));
        } else {
            self.running.push(Reading { serial, path, port: Some(port), token: Some(token), limit, progress });
        }
        spawned.is_ok()
    }

    /// Takes the end of read `serial`: the connection that still waits for it.
    /// None for a job that runs elsewhere.
    pub fn finish(&mut self, serial: u64) -> Option<Option<Token>> {
        let at = self.running.iter().position(|reading| reading.serial == serial)?;
        Some(self.running.remove(at).token)
    }

    /// How long until a read that a connection waits for, or the wait for its
    /// turn, is over its limit.
    pub fn time_left(&self) -> Option<Duration> {
        let reads = self.running.iter().filter(|reading| reading.token.is_some()).map(Reading::time_left);
        reads.chain(self.queue.iter().map(Waiting::time_left)).min()
    }

    /// Takes the connections whose read, or whose wait for its turn, is over its
    /// limit.
    pub fn take_stalled(&mut self) -> Vec<Token> {
        let over = self.running.iter_mut().filter(|reading| reading.time_left().is_zero());
        let mut stalled: Vec<Token> = over.filter_map(|reading| reading.token.take()).collect();
        stalled.append(&mut self.drop_queued(&|waiting| waiting.time_left().is_zero()));
        stalled
    }

    /// Whether the part of the connection `token` waits for its turn.
    pub fn is_queued(&self, token: Token) -> bool {
        self.queue.iter().any(|waiting| waiting.whom.token == token)
    }

    /// Lets go of the part that waits for the connection `token`, which closes.
    pub fn leave(&mut self, token: Token) {
        if self.is_queued(token) {
            self.drop_queued(&|waiting| waiting.whom.token == token);
        }
    }

    /// Drops the waiting parts that `picks` picks, and gives their connections.
    fn drop_queued(&mut self, picks: &dyn Fn(&Waiting) -> bool) -> Vec<Token> {
        let (dropped, kept): (VecDeque<_>, _) = std::mem::take(&mut self.queue).into_iter().partition(picks);
        self.queue = kept;
        let tokens = dropped.iter().map(|waiting| waiting.whom.token).collect();
        if !dropped.is_empty() {
            // Their files are closed on one thread, as a close may wait too.
            let close = move || {
                fault::follow(Arc::default());
                drop(dropped);
            };
            let _ = fault::spawn("close", STACK, Box::new(close));
        }
        tokens
    }

    /// Lets go of the reads of the project on `port`, which is released, and
    /// takes the connections that wait for one.
    pub fn release(&mut self, port: u16) -> Vec<Token> {
        let own = self.running.iter_mut().filter(|reading| reading.port == Some(port));
        let mut waiting: Vec<Token> = own
            .filter_map(|reading| {
                reading.port = None;
                reading.token.take()
            })
            .collect();
        waiting.append(&mut self.drop_queued(&|queued| queued.whom.port == port));
        waiting
    }
}

impl Waiting {
    fn time_left(&self) -> Duration {
        self.whom.limit.saturating_sub(self.since.elapsed())
    }
}

impl Reading {
    fn time_left(&self) -> Duration {
        self.limit.saturating_sub(self.progress.read_time())
    }
}
