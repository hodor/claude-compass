//! The write lane: each post runs on a thread of its own, at most `FOR_ONE` for
//! a project and `FOR_ALL` in the process. The others wait in the order they
//! arrived, and a post passes only those of a project that has its share. A post
//! whose read is over its limit keeps its place in its project's share, and
//! leaves the one in the share of the process. It is answered as refused and
//! stores nothing, unless it has begun to write: then it is answered at its end.

use std::collections::VecDeque;
use std::sync::Arc;
use std::time::Duration;

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress};
use crate::project::{Asked, Memory, Reply, STACK, Shared, next_serial, run_route};
use crate::queue::Sender;

/// The most posts of one project that run at once.
const FOR_ONE: usize = 8;
/// The most posts of the process that run at once.
const FOR_ALL: usize = 32;

/// How long a write that hangs keeps the process from its end.
const WRITE_WAIT: Duration = Duration::from_secs(30);

/// A post that runs.
struct Post {
    serial: u64,
    project: Arc<Shared>,
    /// The connection that waits for it, if one still does.
    token: Option<Token>,
    progress: Arc<Progress>,
    /// Whether a read of it is over its limit.
    stalled: bool,
}

impl Post {
    /// Whether the process stays for the end of the post.
    fn is_waited_for(&self) -> bool {
        self.token.is_some() && (!self.stalled || !self.wait_left().is_zero())
    }

    /// How long the end of the process still waits for a post over its limit, zero
    /// for one that nobody waits for.
    fn wait_left(&self) -> Duration {
        match self.token {
            Some(_) => WRITE_WAIT.saturating_sub(self.progress.read_time()),
            None => Duration::ZERO,
        }
    }
}

#[derive(Default)]
pub struct Posts {
    queue: VecDeque<(Arc<Shared>, Box<Asked>)>,
    running: Vec<Post>,
}

impl Posts {
    pub fn push(&mut self, project: Arc<Shared>, asked: Box<Asked>) {
        self.queue.push_back((project, asked));
    }

    /// The place in the queue of the post whose turn has come.
    fn find_next(&self) -> Option<usize> {
        if self.running.iter().filter(|post| !post.stalled).count() >= FOR_ALL {
            return None;
        }
        let count = |of: &Arc<Shared>| self.running.iter().filter(|post| Arc::ptr_eq(&post.project, of)).count();
        self.queue.iter().position(|(project, _)| count(project) < FOR_ONE)
    }

    /// Starts the posts whose turn has come, and returns the connections of those
    /// that could not be started.
    pub fn start(&mut self, replies: &Sender<Reply>, waker: &Arc<Waker>) -> Vec<Token> {
        let mut failed = Vec::new();
        while let Some((project, asked)) = self.find_next().and_then(|at| self.queue.remove(at)) {
            let (serial, port, token) = (next_serial(), project.port, asked.token);
            let of = Arc::clone(&project);
            let progress = Arc::new(Progress::default());
            let (replies, waker, held) = (replies.clone(), Arc::clone(waker), Arc::clone(&progress));
            let spawned = fault::spawn(
                "post",
                STACK,
                Box::new(move || {
                    fault::follow(held);
                    let done = fault::guard(Context::Project(project.vault.clone()), || {
                        run_route(*asked, &project, &mut Memory::new(&project.vault), None)
                    });
                    let (done, wakes) = done.map_or((None, false), |(done, wakes)| (Some(done), wakes));
                    let _ = replies.send(Reply { port, serial, done, memory: None, wakes });
                    let _ = waker.wake();
                }),
            );
            match spawned {
                Ok(_) => self.running.push(Post { serial, project: of, token: Some(token), progress, stalled: false }),
                Err(error) => {
                    fault::report(&format!("post: {error}"));
                    failed.push(token);
                }
            }
        }
        failed
    }

    /// Takes the end of post `serial`: the connection that still waits for it.
    /// None for a job that is no post.
    pub fn finish(&mut self, serial: u64) -> Option<Option<Token>> {
        let at = self.running.iter().position(|post| post.serial == serial)?;
        Some(self.running.remove(at).token)
    }

    /// How long until the read of a post is over its limit, zero once one is, or
    /// until one that writes is waited for no longer.
    pub fn time_left(&self) -> Option<Duration> {
        let left = |post: &Post| match post.stalled {
            false => Some(post.progress.time_left()),
            true => Some(post.wait_left()).filter(|left| !left.is_zero()),
        };
        self.running.iter().filter_map(left).min()
    }

    /// Marks the posts whose read is over its limit, and returns the project of
    /// each and the connection to answer as refused. One that has begun to write
    /// is answered at its end.
    pub fn take_stalled(&mut self) -> Vec<(Arc<Shared>, Option<Token>)> {
        let over = self.running.iter_mut().filter(|post| !post.stalled && post.progress.time_left().is_zero());
        over.map(|post| {
            post.stalled = true;
            let is_refused = post.progress.give_up();
            (Arc::clone(&post.project), if is_refused { post.token.take() } else { None })
        })
        .collect()
    }

    /// Whether a read of a post of `project` is over its limit. One attached
    /// again after a stop is another project.
    pub fn is_stalled(&self, project: &Arc<Shared>) -> bool {
        self.running.iter().any(|post| post.stalled && Arc::ptr_eq(&post.project, project))
    }

    /// Drops the posts of the project on `port` that have not begun, and returns
    /// their connections.
    pub fn take_waiting(&mut self, port: u16) -> Vec<Token> {
        let mut tokens = Vec::new();
        self.queue.retain(|(project, asked)| {
            if project.port == port {
                tokens.push(asked.token);
            }
            project.port != port
        });
        tokens
    }

    /// Whether a post is at work, or waits for its turn. One whose folder does
    /// not answer is waited for while it writes, for `WRITE_WAIT` at most.
    pub fn is_busy(&self) -> bool {
        !self.queue.is_empty() || self.running.iter().any(Post::is_waited_for)
    }

    /// Whether no post runs, one that nobody waits for included.
    pub fn is_idle(&self) -> bool {
        self.running.is_empty()
    }

    /// Gives up every post that has not begun to write, and returns their
    /// connections. None of them stores anything.
    pub fn give_up(&mut self) -> Vec<Token> {
        let mut tokens: Vec<Token> = self.queue.drain(..).map(|(_, asked)| asked.token).collect();
        for post in self.running.iter_mut().filter(|post| post.progress.give_up()) {
            post.stalled = true;
            tokens.extend(post.token.take());
        }
        tokens
    }

    /// Whether the connection `token` waits for a post.
    pub fn is_awaited_by(&self, token: Token) -> bool {
        self.running.iter().any(|post| post.token == Some(token))
    }
}
