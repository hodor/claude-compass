//! When a project's timers are due. A project with a page connected has none.
//! Once its last page has left, the watch of its review folder has a time to
//! end, and the project a time to be released, at which its open reviews are
//! read again. The next end of a review by age has a timer of its own, so the
//! release time of a project whose last open review ends by age counts from
//! that end.

use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

/// An end by age this close ahead has come.
const AGE_SLACK: Duration = Duration::from_millis(50);
/// Added to the time until a review ends by age, so that it has ended when the
/// timer fires.
const AGE_MARGIN: f64 = 0.01;
/// The longest the timer of an end by age sleeps.
const AGE_LIMIT: f64 = 24.0 * 3600.0;

/// The two times of the service.
#[derive(Clone, Copy)]
pub struct Times {
    /// How long the review folder stays watched after the last page left.
    pub watch: Duration,
    /// How long a project with no page and no open review stays served.
    pub release: Duration,
}

impl Default for Times {
    fn default() -> Self {
        Self { watch: Duration::from_secs(60), release: Duration::from_secs(3600) }
    }
}

/// What a reading of a project's files finds of its open reviews.
pub enum Open {
    Nothing,
    /// Some review is open; the time until age ends the next one, None when
    /// age ends none.
    Reviews(Option<Duration>),
}

impl Open {
    /// From the reviews that are not over, each with the time age ends it in
    /// seconds since the epoch.
    pub fn of(reviews: &[(String, Option<f64>)]) -> Self {
        if reviews.is_empty() {
            return Self::Nothing;
        }
        let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64());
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

    /// Starts the release time of a project with no page.
    pub fn start_release(&mut self, now: Instant, times: Times, open: Open) {
        self.release_at = Some(now + times.release);
        self.age_at = match open {
            Open::Reviews(next) => next.map(|next| now + next),
            Open::Nothing => None,
        };
    }

    /// Whether the watch is due to end; it is told once.
    pub fn take_watch_end(&mut self, now: Instant) -> bool {
        let due = self.watch_ends.is_some_and(|at| at <= now);
        if due {
            self.watch_ends = None;
        }
        due
    }

    /// Whether the open reviews are to be read again.
    pub fn needs_reading(&self, now: Instant) -> bool {
        self.release_at.is_some_and(|at| at <= now) || self.age_at.is_some_and(|at| at <= now)
    }

    /// Acts on the timers that are due, given what a reading just found, and
    /// returns whether the project is to be released.
    pub fn expire(&mut self, now: Instant, times: Times, open: Open) -> bool {
        let aged = self.age_at.is_some_and(|at| at <= now + AGE_SLACK);
        let due = self.release_at.is_some_and(|at| at <= now);
        match open {
            Open::Nothing if aged => {
                self.start_release(now, times, Open::Nothing);
                false
            }
            Open::Nothing => due,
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
        [self.watch_ends, self.release_at, self.age_at].into_iter().flatten().min()
    }
}
