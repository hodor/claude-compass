//! The pages of a project that show a review bar, and the moves offered to
//! them: a new review that a page is to go to. They are the rules of `beat` and
//! of an arrival in `reviewserve.py`, on plain data with the time passed in.

use std::collections::{HashMap, VecDeque};
use std::mem;
use std::time::{Duration, Instant};

use crate::events::Kept;
use crate::project::next_serial;

/// How long after its last request a page that holds none counts as there.
const LIVE: Duration = Duration::from_secs(3);
/// How long a page that holds no request is remembered.
const KEEP: Duration = Duration::from_secs(120);
/// The longest an arrival waits for the pages it was offered to.
const MOVE_WAIT: Duration = Duration::from_secs(3);
/// How many of the last landings are remembered.
const LANDINGS: usize = 256;

/// A move that waits for its page: its number, and the review it goes to.
struct Offer {
    ticket: u64,
    review: Box<str>,
}

/// One page, by the id it gives itself.
struct Viewer {
    /// The review it shows, or is on its way to.
    review: Box<str>,
    /// Whether it took a move and has not asked again since.
    is_moving: bool,
    offer: Option<Offer>,
    /// The numbers of the requests it holds open.
    open: Vec<u64>,
    beat: Instant,
}

impl Viewer {
    fn is_live(&self, now: Instant) -> bool {
        !self.open.is_empty() || now.saturating_duration_since(self.beat) <= LIVE
    }
}

/// A page that a move was offered to, by its id.
#[allow(dead_code)]
struct Told {
    page: Box<str>,
    ticket: u64,
}

/// A new review offered to the pages that are there.
#[allow(dead_code)]
pub struct Arrival {
    review: Box<str>,
    told: Vec<Told>,
    /// How many live pages showed the review already, or were on their way to it.
    here: usize,
    started: Instant,
}

#[allow(dead_code)]
impl Arrival {
    /// When it stops waiting.
    pub fn deadline(&self) -> Instant {
        self.started + MOVE_WAIT
    }
}

/// The open pages of one project, kept between the jobs of its read lane.
#[derive(Default)]
pub struct Viewers {
    pages: HashMap<Box<str>, Viewer>,
    /// When each of the last pages loaded a review, and which.
    landings: VecDeque<(Instant, Box<str>)>,
    /// The moves of the arrivals under way that a page took, and those that a
    /// newer review took over.
    taken: Vec<u64>,
    superseded: Vec<u64>,
    arrivals: usize,
    pruned: Option<Instant>,
    has_moved: bool,
    /// What the checks of the held connections keep.
    pub kept: Kept,
}

impl Viewers {
    /// Notes that the page `id`, which shows `review`, is there now. Returns the
    /// review it is to go to, once for each move. A page that took a move is on its way until the
    /// page loaded there shows up or it asks again; a move offered meanwhile goes
    /// to the page that lands.
    pub fn beat(&mut self, id: &str, review: &str, now: Instant) -> Option<String> {
        if self.pruned.is_none_or(|at| now.saturating_duration_since(at) > KEEP / 4) {
            self.pruned = Some(now);
            let is_kept = |page: &Viewer| !page.open.is_empty() || now.saturating_duration_since(page.beat) <= KEEP;
            self.pages.retain(|_, page| is_kept(page));
        }
        let page = self.enter(id, review, now);
        page.beat = now;
        let was_moving = mem::take(&mut page.is_moving);
        if *page.review != *review {
            page.review = review.into();
        }
        let offer = page.offer.take();
        if let Some(offer) = &offer {
            (page.is_moving, page.review) = (true, offer.review.clone());
        }
        self.has_moved |= was_moving || offer.is_some();
        offer.map(|offer| {
            self.taken.push(offer.ticket);
            offer.review.into()
        })
    }

    /// The page `id`, which has just loaded `review` when it is not known.
    fn enter(&mut self, id: &str, review: &str, now: Instant) -> &mut Viewer {
        if !self.pages.contains_key(id) {
            let offer = self.settle_landing(review, now);
            let page = Viewer { review: review.into(), is_moving: false, offer, open: Vec::new(), beat: now };
            self.pages.insert(id.into(), page);
            self.has_moved = true;
        }
        self.pages.get_mut(id).expect("the page was just entered")
    }

    /// Records that a page has loaded `review`, and drops the page that was on
    /// its way there, if one is. Returns the move offered to that one meanwhile.
    fn settle_landing(&mut self, review: &str, now: Instant) -> Option<Offer> {
        if self.landings.len() == LANDINGS {
            self.landings.pop_front();
        }
        self.landings.push_back((now, review.into()));
        let is_left = |page: &Viewer| page.is_moving && *page.review == *review && page.is_live(now);
        let left = self.pages.iter().find(|(_, page)| is_left(page)).map(|(id, _)| id.clone())?;
        self.pages.remove(&left)?.offer
    }

    /// Notes that the page `id` holds the request `serial` open: it is there
    /// however long ago it asked.
    pub fn hold_page(&mut self, id: &str, review: &str, serial: u64, now: Instant) {
        let page = self.enter(id, review, now);
        page.beat = now;
        if !page.open.contains(&serial) {
            page.open.push(serial);
        }
    }

    /// Notes that the request `serial` of the page `id` was answered.
    pub fn release_page(&mut self, id: &str, serial: u64, now: Instant) {
        if let Some(page) = self.pages.get_mut(id) {
            page.open.retain(|held| *held != serial);
            page.beat = now;
        }
    }

    /// Notes that the page `id` closed its request `serial`: it is forgotten,
    /// unless it holds another or is on its way to a review, so no new review
    /// waits for it.
    pub fn drop_page(&mut self, id: &str, serial: u64, now: Instant) {
        self.release_page(id, serial, now);
        if self.pages.get(id).is_some_and(|page| page.open.is_empty() && !page.is_moving) {
            self.pages.remove(id);
            self.has_moved = true;
        }
    }

    /// Whether an arrival has to look again: a page took a move, showed up or
    /// left since the last call of this.
    pub fn take_moved(&mut self) -> bool {
        mem::take(&mut self.has_moved) && self.arrivals > 0
    }
}

#[allow(dead_code)]
impl Viewers {
    /// Offers the new `review` to the live pages it is for: `leaves` says
    /// whether a page that shows the review of an id is to go to it. The newest
    /// review wins a page that is on its way to another.
    pub fn begin(&mut self, review: &str, now: Instant, mut leaves: impl FnMut(&str) -> bool) -> Arrival {
        self.arrivals += 1;
        let mut arrival = Arrival { review: review.into(), told: Vec::new(), here: 0, started: now };
        for (id, page) in self.pages.iter_mut().filter(|(_, page)| page.is_live(now)) {
            if *page.review == *review {
                arrival.here += 1;
                continue;
            }
            if (page.offer.is_some() && !page.is_moving) || !leaves(&page.review) {
                continue;
            }
            let ticket = next_serial();
            if let Some(former) = page.offer.replace(Offer { ticket, review: review.into() }) {
                self.superseded.push(former.ticket);
            }
            arrival.told.push(Told { page: id.clone(), ticket });
        }
        arrival
    }

    /// Whether nothing is left to wait for: every page that is there took the
    /// move and showed up.
    pub fn step(&self, arrival: &Arrival, now: Instant) -> bool {
        let is_told = |ticket| arrival.told.iter().any(|told| told.ticket == ticket);
        // The page that landed holds the offer of the one that was on its way.
        let is_offered = |page: &Viewer| page.offer.as_ref().is_some_and(|offer| is_told(offer.ticket));
        if self.pages.values().any(|page| is_offered(page) && page.is_live(now)) {
            return false;
        }
        let picked = self.list_picked(arrival);
        picked.is_empty() || self.count_arrived(arrival, &picked) >= picked.len()
    }

    /// How many pages took the move and then showed up, on the review or again
    /// on the old one, and how many showed the review before.
    pub fn count(&self, arrival: &Arrival) -> (usize, usize) {
        let picked = self.list_picked(arrival);
        (self.count_arrived(arrival, &picked).min(picked.len()), arrival.here)
    }

    /// Takes back the moves of `arrival` that no page took.
    pub fn end(&mut self, arrival: &Arrival) {
        // The list may have been made anew since the arrival began.
        self.arrivals = self.arrivals.saturating_sub(1);
        for Told { page, ticket } in &arrival.told {
            self.taken.retain(|held| held != ticket);
            self.superseded.retain(|held| held != ticket);
            if let Some(page) = self.pages.get_mut(page)
                && page.offer.as_ref().is_some_and(|offer| offer.ticket == *ticket)
            {
                page.offer = None;
            }
        }
    }

    /// The pages whose move was taken, by them or by a newer review.
    fn list_picked<'a>(&self, arrival: &'a Arrival) -> Vec<&'a Told> {
        let is_picked = |told: &&Told| self.taken.contains(&told.ticket) || self.superseded.contains(&told.ticket);
        arrival.told.iter().filter(is_picked).collect()
    }

    /// How many of `picked` are accounted for: the pages that loaded the review
    /// since the arrival began, those that asked again from the old one, and the
    /// moves a newer review took over.
    fn count_arrived(&self, arrival: &Arrival, picked: &[&Told]) -> usize {
        let has_landed = |(at, review): &&(Instant, Box<str>)| *review == arrival.review && *at >= arrival.started;
        let has_stayed = |told: &&&Told| {
            let page = self.pages.get(&told.page);
            self.superseded.contains(&told.ticket) || page.is_some_and(|page| !page.is_moving)
        };
        self.landings.iter().filter(has_landed).count() + picked.iter().filter(has_stayed).count()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A table with the time `at(seconds)` after its start.
    fn start() -> (Viewers, impl Fn(f64) -> Instant) {
        let began = Instant::now();
        (Viewers::default(), move |seconds| began + Duration::from_secs_f64(seconds))
    }

    /// Whether `page` is offered a review that every live page is for.
    fn is_offered(pages: &mut Viewers, page: &str, now: Instant) -> bool {
        let arrival = pages.begin("probe", now, |_| true);
        let is_told = arrival.told.iter().any(|told| *told.page == *page);
        pages.end(&arrival);
        is_told
    }

    #[test]
    fn a_page_is_there_while_it_holds_a_request_and_3_s_after_its_last() {
        let (mut pages, at) = start();
        pages.beat("asked", "old", at(0.0));
        pages.hold_page("holds", "old", 1, at(0.0));
        pages.hold_page("holds", "old", 1, at(0.0));
        assert!(is_offered(&mut pages, "asked", at(3.0)) && !is_offered(&mut pages, "asked", at(3.1)));
        assert!(is_offered(&mut pages, "holds", at(500.0)));
        pages.release_page("holds", 1, at(500.0));
        assert!(is_offered(&mut pages, "holds", at(503.0)) && !is_offered(&mut pages, "holds", at(503.1)));
    }

    #[test]
    fn a_page_that_holds_no_request_is_forgotten_after_120_s() {
        let (mut pages, at) = start();
        pages.beat("gone", "old", at(0.0));
        pages.hold_page("holds", "old", 1, at(0.0));
        pages.beat("other", "old", at(119.0));
        assert_eq!(pages.pages.len(), 3);
        pages.beat("other", "old", at(149.1));
        assert!(!pages.pages.contains_key("gone") && pages.pages.contains_key("holds"));
    }

    #[test]
    fn a_page_that_closed_its_last_request_waits_for_no_review() {
        let (mut pages, at) = start();
        pages.hold_page("page", "old", 1, at(0.0));
        pages.hold_page("page", "old", 2, at(0.0));
        pages.drop_page("page", 1, at(0.0));
        assert!(is_offered(&mut pages, "page", at(0.0)));
        pages.drop_page("page", 2, at(0.0));
        assert!(!is_offered(&mut pages, "page", at(0.0)));
        // One on its way to a review is still expected there.
        pages.hold_page("page", "old", 3, at(1.0));
        let arrival = pages.begin("new", at(1.0), |_| true);
        assert_eq!(pages.beat("page", "old", at(1.0)).as_deref(), Some("new"));
        pages.drop_page("page", 3, at(1.0));
        assert!(!pages.step(&arrival, at(1.0)));
        pages.beat("landed", "new", at(1.5));
        assert!(pages.step(&arrival, at(1.5)));
        assert_eq!(pages.count(&arrival), (1, 0));
        assert!(!pages.pages.contains_key("page"), "the page that moved is the one that landed");
    }

    #[test]
    fn a_move_goes_once_to_each_page_whose_review_it_replaces() {
        let (mut pages, at) = start();
        for (id, review) in [("one", "old"), ("two", "old"), ("other", "apart"), ("there", "new")] {
            pages.beat(id, review, at(0.0));
        }
        let arrival = pages.begin("new", at(1.0), |review| review == "old");
        assert_eq!(arrival.deadline(), at(4.0));
        assert!(!pages.step(&arrival, at(1.0)));
        assert_eq!(pages.beat("other", "apart", at(1.0)), None);
        assert_eq!(pages.beat("one", "old", at(1.0)).as_deref(), Some("new"));
        assert_eq!(pages.count(&arrival), (0, 1));
        // It asks again from the review it was on, so it stays there.
        assert_eq!(pages.beat("one", "old", at(1.1)), None);
        assert_eq!(pages.count(&arrival), (1, 1));
        // The other page is given up once it does not count as there.
        assert!(!pages.step(&arrival, at(3.0)) && pages.step(&arrival, at(3.1)));
        pages.end(&arrival);
        assert_eq!(pages.beat("two", "old", at(3.2)), None, "the move of an arrival that ended is taken");
        assert!(pages.taken.is_empty() && pages.superseded.is_empty());
    }

    #[test]
    fn a_page_that_took_a_move_and_vanished_is_not_counted() {
        let (mut pages, at) = start();
        pages.beat("page", "old", at(0.0));
        let arrival = pages.begin("new", at(0.0), |_| true);
        assert!(pages.beat("page", "old", at(0.1)).is_some());
        assert!(!pages.step(&arrival, at(2.9)));
        assert_eq!(pages.count(&arrival), (0, 0));
    }

    #[test]
    fn the_newest_review_wins_a_page_that_is_on_its_way_to_another() {
        let (mut pages, at) = start();
        pages.beat("page", "old", at(0.0));
        let first = pages.begin("first", at(0.0), |_| true);
        assert_eq!(pages.beat("page", "old", at(0.0)).as_deref(), Some("first"));
        let second = pages.begin("second", at(0.1), |review| review == "first");
        let third = pages.begin("third", at(0.2), |review| review == "first");
        assert_eq!((second.told.len(), third.told.len()), (1, 1));
        assert!(pages.step(&second, at(0.2)), "a move taken over is waited for");
        assert_eq!(pages.count(&second), (1, 0));
        assert_eq!(pages.beat("landed", "first", at(0.3)).as_deref(), Some("third"));
        assert_eq!(pages.count(&first), (1, 0));
        pages.beat("again", "third", at(0.4));
        assert!(pages.step(&third, at(0.4)));
        assert_eq!(pages.count(&third), (1, 0));
    }

    #[test]
    fn a_page_with_an_offer_is_given_no_second_one() {
        let (mut pages, at) = start();
        pages.beat("page", "old", at(0.0));
        let first = pages.begin("first", at(0.0), |_| true);
        assert!(pages.begin("second", at(0.0), |_| true).told.is_empty());
        assert_eq!(pages.beat("page", "old", at(0.1)).as_deref(), Some("first"));
        assert!(!pages.step(&first, at(0.1)));
    }

    #[test]
    fn an_arrival_is_told_of_each_page_that_moves_and_of_no_other_beat() {
        let (mut pages, at) = start();
        pages.beat("page", "old", at(0.0));
        assert!(!pages.take_moved(), "no arrival waits");
        let arrival = pages.begin("new", at(0.0), |_| true);
        assert!(!pages.take_moved());
        pages.beat("page", "old", at(0.1));
        assert!(pages.take_moved(), "the move was taken");
        pages.beat("page", "old", at(0.2));
        assert!(pages.take_moved(), "the page stays");
        pages.beat("page", "old", at(0.3));
        assert!(!pages.take_moved());
        pages.drop_page("page", 0, at(0.4));
        assert!(pages.take_moved(), "the page left");
        pages.end(&arrival);
    }
}
