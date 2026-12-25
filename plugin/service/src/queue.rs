//! The queue by which a thread hands messages to another: the part of
//! `std::sync::mpsc` that the service uses, with one kind of queue, so each
//! message type adds little machine code.

use std::collections::VecDeque;
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::Instant;

struct State<T> {
    waiting: VecDeque<T>,
    /// How many senders there are.
    senders: usize,
    /// Whether the receiver takes no more messages.
    is_closed: bool,
}

struct Shared<T> {
    state: Mutex<State<T>>,
    /// Told when a message comes and when the last sender goes.
    news: Condvar,
}

impl<T> Shared<T> {
    fn lock(&self) -> MutexGuard<'_, State<T>> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Why no message was taken.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Nothing {
    /// None has come so far.
    Yet,
    /// None can come: every sender is gone.
    More,
}

pub struct Sender<T>(Arc<Shared<T>>);

pub struct Receiver<T>(Arc<Shared<T>>);

pub fn channel<T>() -> (Sender<T>, Receiver<T>) {
    let state = Mutex::new(State { waiting: VecDeque::new(), senders: 1, is_closed: false });
    let shared = Arc::new(Shared { state, news: Condvar::new() });
    (Sender(Arc::clone(&shared)), Receiver(shared))
}

impl<T> Sender<T> {
    /// Queues `message`, without waiting; it is dropped and an error told when
    /// the receiver takes no more.
    pub fn send(&self, message: T) -> Result<(), Nothing> {
        let mut state = self.0.lock();
        if state.is_closed {
            drop(state);
            return Err(Nothing::More);
        }
        state.waiting.push_back(message);
        drop(state);
        self.0.news.notify_one();
        Ok(())
    }
}

impl<T> Clone for Sender<T> {
    fn clone(&self) -> Self {
        self.0.lock().senders += 1;
        Self(Arc::clone(&self.0))
    }
}

impl<T> Drop for Sender<T> {
    fn drop(&mut self) {
        self.0.lock().senders -= 1;
        self.0.news.notify_one();
    }
}

impl<T> Receiver<T> {
    /// The next message, waited for until `by`, or without a limit.
    fn wait(&self, by: Option<Instant>) -> Result<T, Nothing> {
        let mut state = self.0.lock();
        loop {
            if let Some(message) = state.waiting.pop_front() {
                return Ok(message);
            }
            if state.senders == 0 {
                return Err(Nothing::More);
            }
            state = if let Some(by) = by {
                let left = by.saturating_duration_since(Instant::now());
                if left.is_zero() {
                    return Err(Nothing::Yet);
                }
                self.0.news.wait_timeout(state, left).unwrap_or_else(PoisonError::into_inner).0
            } else {
                self.0.news.wait(state).unwrap_or_else(PoisonError::into_inner)
            };
        }
    }

    pub fn try_recv(&self) -> Result<T, Nothing> {
        let mut state = self.0.lock();
        let nothing = if state.senders == 0 { Nothing::More } else { Nothing::Yet };
        state.waiting.pop_front().ok_or(nothing)
    }

    pub fn recv_by(&self, by: Instant) -> Result<T, Nothing> {
        self.wait(Some(by))
    }

    /// The one message there is to take, waited for until `by`: a send succeeds
    /// only if its message is returned here.
    pub fn take_by(self, by: Instant) -> Result<T, Nothing> {
        match self.wait(Some(by)) {
            Err(Nothing::Yet) => self.close().pop_front().ok_or(Nothing::Yet),
            told => told,
        }
    }

    /// The messages, each waited for, until every sender is gone.
    #[cfg(any(test, not(windows)))]
    pub fn iter(&self) -> impl Iterator<Item = T> {
        std::iter::from_fn(|| self.wait(None).ok())
    }

    /// Takes no more messages, and drops those not taken.
    fn close(&self) -> VecDeque<T> {
        let mut state = self.0.lock();
        state.is_closed = true;
        std::mem::take(&mut state.waiting)
    }
}

impl<T> Drop for Receiver<T> {
    fn drop(&mut self) {
        // Dropped once the lock is free: a message may hold a sender of its own.
        let _waiting = self.close();
    }
}

#[cfg(test)]
mod tests {
    use std::thread;
    use std::time::Duration;

    use super::*;

    fn soon() -> Instant {
        Instant::now() + Duration::from_millis(20)
    }

    #[test]
    fn messages_come_in_their_order_and_end_with_the_last_sender() {
        let (sender, receiver) = channel();
        let other = sender.clone();
        sender.send(1).unwrap();
        other.send(2).unwrap();
        drop(sender);
        assert_eq!((receiver.try_recv(), receiver.try_recv()), (Ok(1), Ok(2)));
        assert_eq!((receiver.try_recv(), receiver.recv_by(soon())), (Err(Nothing::Yet), Err(Nothing::Yet)));
        drop(other);
        assert_eq!((receiver.try_recv(), receiver.recv_by(soon())), (Err(Nothing::More), Err(Nothing::More)));
    }

    #[test]
    fn a_wait_ends_with_a_message_and_with_the_last_sender() {
        let (sender, receiver) = channel();
        let thread = thread::spawn(move || {
            thread::sleep(Duration::from_millis(50));
            sender.send(7).unwrap();
            thread::sleep(Duration::from_millis(50));
        });
        let by = Instant::now() + Duration::from_secs(20);
        assert_eq!((receiver.recv_by(by), receiver.recv_by(by)), (Ok(7), Err(Nothing::More)));
        assert!(Instant::now() < by);
        thread.join().unwrap();
    }

    #[test]
    fn a_receiver_that_is_gone_refuses_messages_and_drops_those_it_held() {
        let (sender, receiver) = channel();
        let (held, answer) = channel::<()>();
        sender.send(held).unwrap();
        drop(receiver);
        assert_eq!(answer.try_recv(), Err(Nothing::More));
        assert_eq!(sender.send(channel().0), Err(Nothing::More));
    }

    #[test]
    fn a_send_after_the_one_wait_is_over_fails() {
        let (sender, receiver) = channel();
        assert_eq!(receiver.take_by(soon()), Err(Nothing::Yet));
        assert_eq!(sender.send(1), Err(Nothing::More));
        let (sender, receiver) = channel();
        sender.send(2).unwrap();
        assert_eq!(receiver.take_by(Instant::now()), Ok(2));
    }
}
