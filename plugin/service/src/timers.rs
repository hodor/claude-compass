//! When a project's timers are due. A project with a page connected has none.
//! Once its last page has left, the watch of its review folder has a time to
//! end, and the project a time to be released, at which its reviews are read
//! again. The next end of a review by age has a timer of its own, so the
//! release time of a project whose last open review ends by age counts from
//! that end. A review that ended before its age end, as a closed one does,
//! leaves the release time as it is. A reading takes its time: while one is
//! awaited, the release and age timers wait for it.

use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

/// Added to the time until a review ends by age, so that it has ended when the
/// timer fires.
const AGE_MARGIN: f64 = 0.01;
/// The longest the timer of an end by age sleeps.
const AGE_LIMIT: f64 = 24.0 * 3600.0;
/// The longest time since an end by age that is told apart: longer than any
/// release time.
const SINCE_LIMIT: f64 = u32::MAX as f64;

/// The two times of the service.
#[derive(Clone, Copy)]
pub struct Times {
    /// How long the review folder stays watched after the last page left, and
    /// the process stays for the main page after its last one left.
    pub watch: Duration,
    /// How long a project with no page and no open review stays served, and a
    /// process that serves no project stays after a request for the main page.
    pub release: Duration,
}

impl Default for Times {
    fn default() -> Self {
        Self { watch: Duration::from_secs(60), release: Duration::from_secs(3600) }
    }
}

/// What a reading of a project's files finds of its open reviews.
pub enum Open {
    /// No review is open; the time since age ended the last one it ended, None
    /// when age ended none.
    Nothing(Option<Duration>),
    /// Some review is open; the time until age ends the next one, None when
    /// age ends none.
    Reviews(Option<Duration>),
    /// The project folder is not there, or its reviews cannot be listed.
    Unread,
}

impl Open {
    /// From the reviews that are not over, each with the time age ends it, and
    /// the latest end of a review that age ended, both in seconds since the
    /// epoch.
    pub fn of(reviews: &[(String, Option<f64>)], last_aged: Option<f64>) -> Self {
        let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64());
        if reviews.is_empty() {
            return Self::Nothing(last_aged.map(|at| Duration::from_secs_f64((now - at).clamp(0.0, SINCE_LIMIT))));
        }
        let next = reviews.iter().filter_map(|(_, ends)| *ends).reduce(f64::min);
        Self::Reviews(next.map(|ends| Duration::from_secs_f64((ends - now).clamp(0.0, AGE_LIMIT) + AGE_MARGIN)))
    }
}

/// The pages and the timers of one project.
#[derive(Default)]
pub struct Clock {
    pages: usize,
    watch_ends: Option<Instant>,
    release_at: Option<Instant>,
    age_at: Option<Instant>,
    /// Whether a reading of the reviews is awaited.
    reading: bool,
    /// Whether the reviews could not be read when the release time was last over,
    /// nor since.
    was_unread: bool,
}

impl Clock {
    pub fn has_no_page(&self) -> bool {
        self.pages == 0
    }

    /// A page connected: no timer runs while it stays.
    pub fn join(&mut self) {
        *self = Self { pages: self.pages + 1, ..Self::default() };
    }

    /// A page left. When it was the last, the watch gets its time to end and
    /// this is true: the release time is then to be started.
    pub fn leave(&mut self, now: Instant, times: Times) -> bool {
        self.pages = self.pages.saturating_sub(1);
        if self.pages > 0 {
            return false;
        }
        self.watch_ends = Some(now + times.watch);
        true
    }

    /// A request with no page connected left something to keep: the watch gets its
    /// time to end, if it has none, and what is kept ends with it.
    pub fn keep_watch(&mut self, now: Instant, times: Times) {
        if self.pages == 0 {
            self.watch_ends.get_or_insert(now + times.watch);
        }
    }

    /// Starts the release time of a project with no page, whose reviews are
    /// then read.
    pub fn start_release(&mut self, now: Instant, times: Times) {
        self.release_at = Some(now + times.release);
        self.age_at = None;
        self.reading = true;
        self.was_unread = false;
    }

    /// The reviews are being read again for a timer that is due.
    pub fn await_reading(&mut self) {
        self.reading = true;
    }

    /// Takes what a reading found, None when it failed, and returns whether the
    /// project is to be released. A project with a page takes nothing from it.
    pub fn read(&mut self, now: Instant, times: Times, open: Option<Open>) -> bool {
        self.reading = false;
        self.was_unread &= matches!(open, None | Some(Open::Unread));
        if self.pages > 0 || self.release_at.is_none() {
            return false;
        }
        match open {
            None => {
                // Nothing is known of the reviews, so the project stays.
                if self.release_at.is_some_and(|at| at <= now) {
                    self.release_at = Some(now + times.release);
                }
                self.age_at = None;
                false
            }
            Some(open) if self.needs_reading(now) => self.expire(now, times, open),
            Some(open) => {
                self.age_at = match open {
                    Open::Reviews(next) => next.map(|next| now + next),
                    Open::Nothing(_) | Open::Unread => None,
                };
                false
            }
        }
    }

    /// Whether the watch is due to end; it is told once.
    pub fn take_watch_end(&mut self, now: Instant) -> bool {
        let due = self.watch_ends.is_some_and(|at| at <= now);
        if due {
            self.watch_ends = None;
        }
        due
    }

    /// Whether the reviews are to be read again.
    pub fn needs_reading(&self, now: Instant) -> bool {
        !self.reading && (self.release_at.is_some_and(|at| at <= now) || self.age_at.is_some_and(|at| at <= now))
    }

    /// Acts on the timers that are due, given what a reading just found, and
    /// returns whether the project is to be released.
    fn expire(&mut self, now: Instant, times: Times, open: Open) -> bool {
        let due = self.release_at.is_some_and(|at| at <= now);
        let was_unread = self.was_unread;
        self.was_unread |= due && matches!(open, Open::Unread);
        match open {
            // The folder may be away for a moment, so the project stays for one more
            // release time.
            Open::Unread => {
                self.age_at = None;
                if due && !was_unread {
                    self.release_at = Some(now + times.release);
                }
                due && was_unread
            }
            Open::Nothing(since_aged) => {
                self.age_at = None;
                // The release time counts from the end by age when that is the
                // later start.
                if let Some(since) = since_aged {
                    self.release_at = self.release_at.max(Some(now + times.release.saturating_sub(since)));
                }
                self.release_at.is_some_and(|at| at <= now)
            }
            Open::Reviews(next) => {
                self.age_at = next.map(|next| now + next);
                if due {
                    self.release_at = Some(now + times.release);
                }
                false
            }
        }
    }

    /// When the next timer is due.
    pub fn next_due(&self) -> Option<Instant> {
        let (release_at, age_at) = if self.reading { (None, None) } else { (self.release_at, self.age_at) };
        [self.watch_ends, release_at, age_at].into_iter().flatten().min()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_project_whose_reviews_cannot_be_read_is_released_at_the_second_release_time_in_a_row() {
        let (start, times) = (Instant::now(), Times::default());
        let at = |turns: u32| start + times.release * turns;
        let mut clock = Clock::default();
        clock.join();
        clock.leave(start, times);
        clock.start_release(start, times);
        assert!(!clock.read(start, times, Some(Open::Unread)), "the release time only begins");
        let mut read = |turn: u32, open: Open| {
            assert!(clock.needs_reading(at(turn)));
            clock.await_reading();
            clock.read(at(turn), times, Some(open))
        };
        assert!(!read(1, Open::Unread));
        assert!(!read(2, Open::Reviews(None)));
        assert!(!read(3, Open::Unread), "it was read in between");
        assert!(read(4, Open::Unread));
        clock.start_release(at(4), times);
        assert!(!clock.read(at(4), times, Some(Open::Reviews(None))));
        assert!(!clock.read(at(5), times, Some(Open::Unread)), "it was read as the release time began");
    }

    #[test]
    fn what_a_request_leaves_is_kept_for_the_watch_time_and_no_timer_runs_with_a_page() {
        let (now, times) = (Instant::now(), Times::default());
        let mut clock = Clock::default();
        clock.keep_watch(now, times);
        clock.keep_watch(now + Duration::from_secs(30), times);
        assert_eq!(clock.next_due(), Some(now + times.watch));
        assert!(!clock.take_watch_end(now) && clock.take_watch_end(now + times.watch));
        assert_eq!(clock.next_due(), None);
        clock.join();
        clock.keep_watch(now, times);
        assert_eq!(clock.next_due(), None);
    }
}
