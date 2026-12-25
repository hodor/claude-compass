//! The routes that hold a page's connection open: the event stream of a page and
//! the live request of its bar. A page is told what its own state lacks: the
//! service keeps what the page has heard and looks at the files again, so a page
//! that is slow to read hears the newest state and not each one before it.

use std::cell::{Cell, OnceCell};
use std::collections::HashMap;
use std::hash::{DefaultHasher, Hasher};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, Weak};
use std::time::{Duration, Instant};
use std::{fs, io, iter, mem};

use sha2::{Digest, Sha256};

use crate::http::{Head, write_head, write_stream_head};
use crate::pages::refuse_missing;
use crate::project::{Memory, PAGES, next_serial, note_change};
use crate::pyvalue::{Form, Value, dumps, loads, to_os, write_string};
use crate::routes::{Access, Body, Call, Check, Ground, Hold, Lane, News, Route, Served, Shape};
use crate::server::{Answer, decode_query};
use crate::session::{
    Known, Mark, Page, Proposal, frame_notes, hold_within, holds_more, is_view, mark, page_ids, proposals_of,
    remember_notes, tour_key, tour_plan,
};
use crate::status::{AnswerState, Shown};
use crate::waiting::{Listing, Meta, NoPage, REQUEST, Reader, Standing, beside};
use crate::{fault, proof};

pub const ROUTES: &[Route] = &[
    Route {
        method: "GET",
        shape: Shape::Page("events"),
        access: Access::Token,
        lane: Lane::Read,
        body: Body::None,
        run: open_stream,
    },
    Route {
        method: "GET",
        shape: Shape::Bar("live"),
        access: Access::Token,
        lane: Lane::Read,
        body: Body::None,
        run: open_live,
    },
];

/// The first and the longest pause before what another program or a save held is
/// looked at again.
const HELD_PAUSE: Duration = Duration::from_millis(20);
const HELD_PAUSE_LIMIT: Duration = Duration::from_secs(1);
/// The shortest wait until a status that time alone can change is judged again.
const JUDGE_SECONDS: f64 = 1.0;
/// How long after age ended a review its pages are checked.
const AFTER_END_SECONDS: f64 = 0.01;
/// The most bytes of replies that may wait for a page when more are told. Its
/// stream then ends, and the browser opens another.
const BACKLOG: u64 = 16 * 1024 * 1024;
/// How long one look at the review folder serves the checks that follow it,
/// while nothing changes.
const LOOK_LASTS: Duration = Duration::from_millis(100);

/// The folder of the document of the page that `call` addresses, a page of a
/// review that is not over; None when it is not watched.
pub fn find_page_folder(call: &mut Call<'_>) -> Result<Option<PathBuf>, Answer> {
    call.ground.memory.files.open_page(&call.address.id, &call.address.position).map_err(|refused| match refused {
        NoPage::Missing(why) => refuse_missing(why),
        NoPage::Over => Answer::refusal(410),
        NoPage::NotANumber => Answer::refusal(400),
        NoPage::NotListed => Answer::refusal(404),
    })
}

/// The first value of the field `name` of `query` that is not empty.
fn read_field(query: &str, name: &str) -> Option<String> {
    let fields = query.split('&').filter_map(|field| field.split_once('='));
    let mut named = fields.filter(|(held, value)| !value.is_empty() && decode_query(held) == name.as_bytes());
    named.next().map(|(_, value)| String::from_utf8_lossy(&decode_query(value)).into_owned())
}

/// `GET /r/<id>/<i>/<token>/events[?page=<hash>&view=<view>]`: the event stream of
/// a page of a review that is not over, opened by the event `hello`. `page` is the
/// SHA-256 of the page file as the page was served, and `view` the name of that
/// load of the page.
fn open_stream(call: &mut Call<'_>) -> Result<Served, Answer> {
    let folder = find_page_folder(call)?;
    let (ground, address) = (&mut call.ground, &call.address);
    // The questions on the pages of an answered review change with no file of
    // the review folder.
    let Memory { files, list, .. } = &mut *ground.memory;
    ground.wakes |= list.version() > 0 && (list.catch_up(files, true) || list.is_unlisted());
    let position = address.position.parse().map_err(|_| Answer::refusal(400))?;
    let served = read_field(&call.request.query, "page").filter(|hash| is_hash(hash));
    let document = served.and_then(|served| {
        let files = &mut ground.memory.files;
        let listing = files.list_folder().unwrap_or_else(|_| files.list_request(&address.id));
        let mut reader = files.read(&listing);
        let (_, request) = reader.find(&address.id).ok()?;
        Some(Document { path: reader.locate(&request, position)?, served, seen: None, differs: false })
    });
    let notes = format!("{}.notes.{position}.json", address.id);
    let view = read_field(&call.request.query, "view").filter(|view| is_view(view)).unwrap_or_default();
    let stream = Stream {
        review: address.id.clone(),
        document,
        session: ground.project.sessions.get(&address.id, position, &view),
        view,
        told: None,
        pause: Pause::default(),
        passed: ground.memory.viewers.kept.pages.get(&notes).map_or(0, |page| page.replied),
        notes,
    };
    let mut opening = Vec::new();
    write_stream_head(&mut opening, "");
    opening.extend_from_slice(b"event: hello\ndata: {}\n\n");
    Ok(Served::Hold(Hold { folder, opening, check: Box::new(stream) }))
}

/// `GET /r/<id>/<token>/live?page=<page id>[&seen=<version>&at=<mark>]`: the
/// request that a bar of any review keeps open until there is news for it. `seen`
/// is the version of the waiting list and `at` the mark that it was drawn with.
fn open_live(call: &mut Call<'_>) -> Result<Served, Answer> {
    let query = &call.request.query;
    let page = read_field(query, "page").filter(|id| is_view(id)).ok_or_else(|| Answer::refusal(400))?;
    let is_version = |text: &String| text.len() <= 15 && text.bytes().all(|byte| byte.is_ascii_digit());
    let bar = Bar {
        review: call.address.id.clone(),
        page,
        serial: next_serial(),
        seen: read_field(query, "seen").filter(is_version).and_then(|seen| seen.parse().ok()),
        mark: read_field(query, "at"),
        pause: Pause::default(),
    };
    Ok(Served::Hold(Hold { folder: None, opening: Vec::new(), check: Box::new(bar) }))
}

/// Whether `text` is a SHA-256 as 64 hex digits in lower case.
fn is_hash(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// What the checks of a project keep between its jobs.
#[derive(Default)]
pub struct Kept {
    /// By the name of the notes file of each page that was opened.
    pages: HashMap<String, KeptPage>,
    /// When age next ends a review, in seconds since the epoch.
    next_end: f64,
    /// Whether a notes file changed that the waiting list has not taken in.
    is_behind: bool,
    /// The changed files that another program kept from being read, and when to
    /// read them again.
    unread: Option<(Vec<String>, Instant)>,
    /// Whether the review folder could not be listed at the last look.
    is_unlisted: bool,
    pause: Pause,
    /// The last look, for the next check.
    look: Option<Box<FolderLook>>,
}

impl Kept {
    /// Lets go of what only serves checks that follow each other.
    pub fn rest(&mut self) {
        self.look = None;
    }

    /// Keeps those of the changed files `names` that nobody can read yet, which
    /// the waiting list lacks until then.
    fn keep_unread(&mut self, review: &Path, mut names: Vec<String>) {
        names.retain(|name| {
            let is_absent = |error: io::Error| error.kind() == io::ErrorKind::NotFound;
            name.ends_with(".json") && fs::File::open(review.join(to_os(name))).is_err_and(|error| !is_absent(error))
        });
        self.unread = self.pause.next(!names.is_empty()).map(|pause| (names, Instant::now() + pause));
    }

    /// Keeps the changed files `names` until the review folder, which could not be
    /// listed now, can be, and returns the time until the next look.
    fn hold_back(&mut self, mut names: Vec<String>) -> Duration {
        self.take_unread(&mut names);
        let pause = self.pause.next(true).unwrap_or_default();
        self.is_unlisted = true;
        self.unread = Some((names, Instant::now() + pause));
        pause
    }

    /// Adds the files that could not be read to the changed files `names`.
    fn take_unread(&mut self, names: &mut Vec<String>) {
        self.unread.take().into_iter().flat_map(|(unread, _)| unread).for_each(|name| note_change(names, name));
    }

    /// The seconds until what could not be read is read again.
    fn read_again(&self) -> Option<f64> {
        let (_, at) = self.unread.as_ref()?;
        Some(at.saturating_duration_since(Instant::now()).as_secs_f64())
    }
}

/// What is kept of one page of a review, for all that show it.
#[derive(Default)]
struct KeptPage {
    /// The time and size at which its file was hashed, and the hash.
    hashed: Option<(Meta, String)>,
    /// The notes last told, and the bytes of the replies told before them and
    /// with them.
    last: Weak<Value>,
    before: u64,
    replied: u64,
    /// The notes last read, and the hash of what they say.
    read: Option<(Weak<Value>, u64)>,
}

impl KeptPage {
    /// The hash of what the notes `body` say, made once for all pages.
    fn hash(&mut self, body: &Arc<Value>) -> u64 {
        if let Some((_, hash)) = self.read.as_ref().filter(|(read, _)| read.as_ptr() == Arc::as_ptr(body)) {
            return *hash;
        }
        let mut hasher = DefaultHasher::new();
        hasher.write(write(Some(body), Form::Line).as_bytes());
        self.read = Some((Arc::downgrade(body), hasher.finish()));
        hasher.finish()
    }

    /// Counts the `bytes` that tell the notes `body`, once for all pages.
    fn add_replies(&mut self, body: &Arc<Value>, bytes: usize) {
        if self.last.as_ptr() != Arc::as_ptr(body) {
            self.last = Arc::downgrade(body);
            self.before = self.replied;
            self.replied += bytes as u64;
        }
    }
}

/// One look at the review folder, for the checks that follow each other. What the
/// files say of a review is found out once, when the first check asks for it.
struct FolderLook {
    at: Instant,
    listing: Listing,
    /// Whether the waiting list took in the pages of the answered reviews.
    has_caught_up: bool,
    reviews: Vec<ReviewLook>,
    /// The `replies` message of the notes of each hash, for the pages that know
    /// every note by its id in the file.
    replies: Vec<(u64, Arc<str>)>,
}

impl FolderLook {
    /// The look that serves a check now. Takes the changes of the folder in, and
    /// brings the waiting list up to date with them. The error is the time until
    /// the next look at a folder that cannot be listed now: until then all that is
    /// known of the reviews stands.
    fn take(ground: &mut Ground<'_>) -> Result<Box<Self>, Duration> {
        let Memory { files, list, viewers, changed } = &mut *ground.memory;
        let kept = &mut viewers.kept;
        let mut names = mem::take(changed);
        if names.is_empty()
            && kept.is_unlisted
            && let Some((_, at)) = &kept.unread
            && let Some(left) = at.checked_duration_since(Instant::now()).filter(|left| !left.is_zero())
        {
            return Err(left);
        }
        if kept.unread.as_ref().is_some_and(|(_, at)| *at <= Instant::now()) {
            kept.take_unread(&mut names);
        }
        let now = files.now();
        if names.is_empty() && kept.next_end <= now {
            names.push(String::new());
        }
        let is_new = !names.is_empty();
        let held = kept.look.take().filter(|look| !is_new && look.is_fresh());
        names.retain(|name| name != PAGES);
        let look = match held {
            Some(look) => look,
            None => {
                let at = Instant::now();
                let Ok(listing) = files.list_folder() else {
                    return Err(kept.hold_back(names));
                };
                Box::new(Self { at, listing, has_caught_up: false, reviews: Vec::new(), replies: Vec::new() })
            }
        };
        if mem::take(&mut kept.is_unlisted) {
            kept.pause = Pause::default();
        }
        if is_new {
            kept.take_unread(&mut names);
            files.forget(names.iter().map(String::as_str));
            kept.keep_unread(files.review_folder(), names.clone());
        }
        // Which reviews are over follows from the other files.
        kept.is_behind |= names.iter().any(|name| is_said(name));
        names.retain(|name| !is_said(name));
        if !names.is_empty() {
            kept.is_behind = false;
            list.take_changes(files, names.iter().map(String::as_str));
            let open = if list.is_unlisted() { None } else { files.list_open().ok() };
            let Some((open, _)) = open else {
                return Err(kept.hold_back(names));
            };
            let is_open = |id: &str| open.iter().any(|(held, _)| held == id);
            ground.project.sessions.retain(is_open);
            kept.pages.retain(|notes, _| notes.split_once(".notes.").is_some_and(|(id, _)| is_open(id)));
            let ends = open.iter().filter_map(|(_, ends)| *ends);
            kept.next_end = ends.filter(|&end| end > now).fold(f64::INFINITY, f64::min);
        }
        Ok(look)
    }

    /// Whether what it found still stands when no file changed.
    fn is_fresh(&self) -> bool {
        let age = self.at.elapsed();
        let is_due = |again: Option<f64>| again.is_some_and(|again| again <= age.as_secs_f64());
        let lasts = |review: &ReviewLook| {
            let is_whole = !review.is_unread.get() && review.is_held.get() != Some(&true);
            !is_due(review.status.get().and_then(|(_, again)| *again)) && (is_whole || age < HELD_PAUSE)
        };
        age < LOOK_LASTS && self.reviews.iter().all(lasts)
    }
}

/// What `reviews` holds of the review `id`, added when it is asked for first.
fn find_review<'a>(reviews: &'a mut Vec<ReviewLook>, id: &str) -> &'a ReviewLook {
    let is_named = |review: &ReviewLook| review.name.strip_suffix(REQUEST) == Some(id);
    let at = reviews.iter().position(is_named).unwrap_or_else(|| {
        reviews.push(ReviewLook { name: format!("{id}{REQUEST}"), ..ReviewLook::default() });
        reviews.len() - 1
    });
    &reviews[at]
}

/// The `replies` message of `notes`, those of a file whose hash is `said`, which
/// `replies` keeps.
fn tell_replies(replies: &mut Vec<(u64, Arc<str>)>, said: u64, notes: Option<&Value>) -> Arc<str> {
    if let Some((_, message)) = replies.iter().find(|(held, _)| *held == said) {
        return Arc::clone(message);
    }
    let message: Arc<str> = write_replies(notes).into();
    replies.push((said, Arc::clone(&message)));
    message
}

/// Whether the file `name` holds only what Compass and the human say on the pages
/// of a review: the notes of one, or the progress of the work.
fn is_said(name: &str) -> bool {
    name.ends_with(".json") && name.contains(".notes.") || name.ends_with(".progress.json")
}

/// What a review's files say at one look.
#[derive(Default)]
struct ReviewLook {
    /// The name of its request file.
    name: String,
    /// Whether a file of the review was kept from being read.
    is_unread: Cell<bool>,
    is_held: OnceCell<bool>,
    works: OnceCell<bool>,
    answer: OnceCell<Option<(AnswerState, usize)>>,
    status: OnceCell<(Option<Shown>, Option<f64>)>,
    mark: OnceCell<String>,
}

impl ReviewLook {
    /// Whether another program keeps a notes file of the review from being read,
    /// so that its status cannot be judged.
    fn is_held(&self, reader: &mut Reader<'_>) -> bool {
        *self.is_held.get_or_init(|| {
            let was_whole = mem::replace(&mut reader.is_whole, true);
            let prefix = beside(&self.name, ".notes.");
            for file in reader.listing.starting(&prefix).filter(|file| file.ends_with(".json")) {
                reader.object(file);
            }
            !mem::replace(&mut reader.is_whole, was_whole)
        })
    }

    /// Whether a file of the review was kept from being read by `reader` or by a
    /// check before it, so that what is told of the review may be old.
    fn is_unread(&self, reader: &Reader<'_>) -> bool {
        self.is_unread.set(self.is_unread.get() || !reader.is_whole);
        self.is_unread.get()
    }

    fn compass_works(&self, reader: &mut Reader<'_>) -> bool {
        let works = *self.works.get_or_init(|| reader.compass_works(&self.name));
        self.is_unread(reader);
        works
    }

    /// The state and the number of the human's answers; None when the request
    /// cannot be read.
    fn answer(&self, reader: &mut Reader<'_>) -> Option<(AnswerState, usize)> {
        let answer = *self.answer.get_or_init(|| {
            let request = reader.request(&self.name)?;
            Some((reader.read_answer_state(&self.name), reader.read_answers(&self.name, &request).files.len()))
        });
        self.is_unread(reader);
        answer
    }

    /// The status that the files say in place of the one Compass wrote.
    fn judged(&self, reader: &mut Reader<'_>) -> Option<&Value> {
        self.status(reader).0.as_ref().filter(|shown| matches!(shown, Shown::Judged(_))).map(Shown::value)
    }

    fn status(&self, reader: &mut Reader<'_>) -> &(Option<Shown>, Option<f64>) {
        let status = self.status.get_or_init(|| reader.judge_status(&self.name));
        self.is_unread(reader);
        status
    }

    fn mark(&self, reader: &mut Reader<'_>) -> &str {
        // The mark holds the status, which says when time alone changes it.
        self.status(reader);
        let mark = self.mark.get_or_init(|| reader.mark_bar(&self.name));
        self.is_unread(reader);
        mark
    }

    /// The seconds until time alone may change the status.
    fn judge_again(&self, reader: &mut Reader<'_>) -> Option<f64> {
        self.status(reader).1.map(|again| again.max(JUDGE_SECONDS))
    }
}

/// The time until the soonest of `seconds`.
fn find_soonest(seconds: impl IntoIterator<Item = Option<f64>>) -> Option<Duration> {
    let soonest = seconds.into_iter().flatten().fold(f64::INFINITY, f64::min);
    Duration::try_from_secs_f64(soonest).ok()
}

/// The seconds from `now` until the pages look at a review that ends by age at
/// `end`.
fn wait_for_end(end: f64, now: f64) -> f64 {
    if end > now { end - now + AFTER_END_SECONDS } else { JUDGE_SECONDS }
}

/// The pause before what was held is looked at again, zero when nothing was.
#[derive(Default)]
struct Pause(Duration);

impl Pause {
    /// The next pause: twice the last one while something `is_held`.
    fn next(&mut self, is_held: bool) -> Option<Duration> {
        self.0 = if is_held { (self.0 * 2).clamp(HELD_PAUSE, HELD_PAUSE_LIMIT) } else { Duration::ZERO };
        is_held.then_some(self.0)
    }
}

/// The page file of an open page, whose bytes had the hash `served` when the
/// page was served.
struct Document {
    path: PathBuf,
    served: String,
    /// The time and size at which the file was last compared.
    seen: Option<Meta>,
    differs: bool,
}

impl Document {
    /// Whether the file differs from the page that was served, and whether another
    /// program keeps it from being read, which leaves the last answer.
    fn compare(&mut self, hashed: &mut Option<(Meta, String)>) -> (bool, bool) {
        if let Some(meta) = Meta::look(&self.path)
            && self.seen != Some(meta)
        {
            let mut held = hashed.take().filter(|(held, _)| *held == meta);
            if held.is_none() {
                fault::tick();
                held = fs::read(&self.path).ok().map(|bytes| (meta, proof::hex(&Sha256::digest(bytes))));
            }
            if let Some((_, hash)) = &held {
                (self.seen, self.differs) = (Some(meta), *hash != self.served);
            }
            *hashed = held;
            return (self.differs, self.seen != Some(meta));
        }
        (self.differs, false)
    }
}

/// The event stream of one open page.
struct Stream {
    review: String,
    /// The name of the page's notes file.
    notes: String,
    /// None for a page that did not say what it was served.
    document: Option<Document>,
    session: Arc<Mutex<Page>>,
    /// The name of the page load, "" for a page that gives none.
    view: String,
    /// None until the session is first read.
    told: Option<Told>,
    pause: Pause,
    /// How many bytes of replies had gone to the pages of its document at its
    /// last check.
    passed: u64,
}

/// What a page has heard.
struct Told {
    /// The status, by its mark, and the tour and the proposed moves of the notes.
    status: Mark,
    /// The mark of the status that the page was served with.
    served: Mark,
    tour: Mark,
    proposals: Vec<Proposal>,
    /// The notes sent, beside those the session knows.
    sent: Known,
    /// The notes file as it was last read, and the hash of what it says.
    notes: Option<(Arc<Value>, u64)>,
    answer: Option<(AnswerState, usize)>,
}

impl Told {
    /// What the page of the session `page` holds from the start.
    fn new(page: &Page) -> Self {
        let proposals = page.proposals.clone();
        Self {
            status: page.status,
            served: page.status,
            tour: page.tour,
            proposals,
            sent: Known::new(),
            notes: None,
            answer: None,
        }
    }

    /// Tells the state of the human's `answer` when it differs.
    fn tell_answer(&mut self, out: &mut Vec<u8>, answer: Option<(AnswerState, usize)>) {
        if let Some((state, count)) = answer.filter(|_| answer != self.answer) {
            self.answer = answer;
            let state = state.as_str();
            say(out, &format!("{{\"type\": \"answer-state\", \"state\": \"{state}\", \"answers\": {count}}}"));
        }
    }

    /// Tells the `status`, None for none, when it differs.
    fn tell_status(&mut self, out: &mut Vec<u8>, status: Option<&Value>) {
        let told = mark(&write(status, Form::Sorted));
        if told != self.status {
            self.status = told;
            say(out, &format!("{{\"type\": \"status\", \"status\": {}}}", write(status, Form::Line)));
        }
    }

    /// Tells the tour of the notes `body`, when it has one that differs.
    fn tell_tour(&mut self, out: &mut Vec<u8>, body: &Value) {
        let steps = body.get("tour").filter(|tour| tour.as_list().is_some_and(|steps| !steps.is_empty()));
        let key = tour_key(Some(body));
        if steps.is_some() && key != self.tour {
            self.tour = key;
            let (steps, plan) = (write(steps, Form::Line), tour_plan(body));
            say(out, &format!("{{\"type\": \"tour\", \"steps\": {steps}, \"plan\": {plan:?}}}"));
        }
    }

    /// Tells each move that `notes`, as the page knows them, propose and did not
    /// before.
    fn tell_moves(&mut self, out: &mut Vec<u8>, notes: &[Value]) {
        let current = proposals_of(notes);
        for proposal in current.iter().filter(|proposal| !self.proposals.contains(proposal)) {
            let (note, card) = (quote_json(&proposal.note), quote_json(&proposal.card));
            say(out, &format!("{{\"type\": \"move-proposal\", \"note\": {note}, \"card_id\": {card}}}"));
        }
        self.proposals = current;
    }
}

impl Check for Stream {
    fn check(&mut self, ground: &mut Ground<'_>) -> News {
        let mut look = match FolderLook::take(ground) {
            Ok(look) => look,
            Err(pause) => return News { again: Some(pause), ..News::default() },
        };
        let news = self.find_news(ground.memory, &mut look);
        ground.memory.viewers.kept.look = Some(look);
        news
    }

    fn shows(&self, review: &str) -> bool {
        self.review == review
    }
}

impl Stream {
    /// What the page has not heard of what `look` found.
    fn find_news(&mut self, memory: &mut Memory, look: &mut FolderLook) -> News {
        let Memory { files, viewers, .. } = memory;
        let FolderLook { listing, reviews, replies: messages, .. } = look;
        let kept = viewers.kept.pages.entry(self.notes.clone()).or_default();
        let mut reader = files.read(listing).in_any_case();
        let review = find_review(reviews, &self.review);
        let mut out = Vec::new();
        let end = |bytes| News { bytes, ends: true, again: None };
        let ends = match reader.standing(&review.name, &self.review) {
            Standing::Open(ends) => ends,
            // With a file that cannot be read now, nothing says that it is over.
            _ if !reader.is_whole => return News { again: self.pause.next(true), ..News::default() },
            Standing::Aged(_) | Standing::Over => {
                // A review that was withdrawn is not finished.
                if reader.listing.has(&review.name) {
                    say(&mut out, r#"{"type": "finished"}"#);
                }
                return end(out);
            }
        };
        if kept.before.saturating_sub(self.passed) > BACKLOG {
            return end(out);
        }
        self.passed = kept.replied;
        let document = self.document.as_mut().map(|document| document.compare(&mut kept.hashed));
        let (differs, is_unread) = document.unwrap_or_default();
        let mut is_held = review.is_held(&mut reader);
        let body =
            reader.object(&self.notes).filter(|body| body.get("notes").is_some_and(|notes| notes.as_list().is_some()));
        // A save that holds the session writes the notes, so the page looks again. A
        // save waits for the session, so no file is read while it is held here.
        let page = hold_within(&self.session, Duration::ZERO);
        if self.told.is_none() {
            self.told = page.as_deref().map(Told::new);
        }
        let Some(told) = &mut self.told else {
            return News { again: self.pause.next(true), ..News::default() };
        };
        // Notes that were written again as they were tell nothing.
        let news = body.map(|body| (kept.hash(&body), body)).filter(|(hash, body)| match &mut told.notes {
            Some((held, said)) if said == hash => {
                *held = Arc::clone(body);
                false
            }
            _ => true,
        });
        let news = news.map(|(said, body)| (said, rename_notes(&self.view, &body), body));
        let served = page.as_deref().zip(news.as_ref()).map(|(page, (_, renamed, body))| {
            let list = renamed.as_ref().or(body.get("notes")).and_then(Value::as_list).unwrap_or_default();
            (holds_more(list, &[&page.known, &told.sent]), page.text)
        });
        drop(page);
        if differs && !review.compass_works(&mut reader) {
            told.tell_answer(&mut out, review.answer(&mut reader));
            say(&mut out, r#"{"type": "page-changed"}"#);
            return end(out);
        }
        let mut moves = Vec::new();
        match (news, served) {
            (Some(_), None) => is_held = true,
            (Some((said, renamed, body)), Some((has_more, text))) => {
                let notes = renamed.as_ref().or(body.get("notes"));
                let list = notes.and_then(Value::as_list).unwrap_or_default();
                let was_served = || {
                    // A note with no id is known by the text that the page was served with.
                    let path = reader.review.join(to_os(&self.notes));
                    fault::tick();
                    told.notes.is_none()
                        && text.is_some_and(|text| fs::read_to_string(path).is_ok_and(|now| mark(&now) == text))
                };
                if has_more && !was_served() {
                    let replies = match renamed {
                        Some(_) => write_replies(notes).into(),
                        None => tell_replies(messages, said, notes),
                    };
                    say(&mut out, &replies);
                    remember_notes(&mut told.sent, list);
                    kept.add_replies(&body, replies.len());
                    self.passed = kept.replied;
                }
                told.tell_tour(&mut out, &body);
                told.tell_moves(&mut moves, list);
                told.notes = Some((body, said));
            }
            (None, _) => {}
        }
        told.tell_answer(&mut out, review.answer(&mut reader));
        if !is_held {
            let judged = review.judged(&mut reader);
            // A page whose notes were not read keeps the status it was served with.
            if judged.is_some() || told.notes.is_some() || told.status != told.served {
                let notes = told.notes.clone();
                let stored = notes.as_ref().and_then(|(body, _)| body.get("status"));
                told.tell_status(&mut out, judged.or(stored.filter(|status| matches!(status, Value::Dict(_)))));
            }
        }
        out.append(&mut moves);
        let is_unread = is_unread || review.is_unread(&reader);
        let again = self.pause.next(is_held || is_unread).or_else(|| {
            let now = reader.now;
            find_soonest([review.judge_again(&mut reader), ends.map(|end| wait_for_end(end, now))])
        });
        News { bytes: out, ends: false, again }
    }
}

/// The notes of `body` as the page load `view` has them, None for one that knows
/// each by its id in the file.
fn rename_notes(view: &str, body: &Value) -> Option<Value> {
    let ids = page_ids(body.get("page_ids"), view);
    if ids.iter().all(|(id, file_id)| id == file_id) {
        return None;
    }
    let mut copy = loads(&write(body.get("notes"), Form::Line))?;
    let Value::List(notes) = &mut copy else {
        return None;
    };
    Some(Value::List(frame_notes(&ids, mem::take(notes))))
}

fn write_replies(notes: Option<&Value>) -> String {
    format!("{{\"type\": \"replies\", \"notes\": {}}}", write(notes, Form::Line))
}

/// `value` as JSON, `null` for none.
fn write(value: Option<&Value>, form: Form) -> String {
    value.and_then(|value| dumps(value, form)).unwrap_or_else(|| "null".to_string())
}

/// `text` as a JSON string.
fn quote_json(text: &str) -> String {
    let mut out = String::new();
    write_string(&mut out, text);
    out
}

/// Writes `message` as one event with no name.
fn say(out: &mut Vec<u8>, message: &str) {
    for part in ["data: ", message, "\n\n"] {
        out.extend_from_slice(part.as_bytes());
    }
}

/// The request that a review bar keeps open for news.
struct Bar {
    review: String,
    /// The id that the page gives itself.
    page: String,
    serial: u64,
    /// The version of the waiting list and the mark of its own review that it
    /// shows, where it asks for a change of them.
    seen: Option<u64>,
    mark: Option<String>,
    pause: Pause,
}

impl Bar {
    /// The news of the bar, and when to look again with none.
    fn find_news(&mut self, ground: &mut Ground<'_>) -> Result<String, Option<Duration>> {
        let now = Instant::now();
        let viewers = &mut ground.memory.viewers;
        viewers.hold_page(&self.page, &self.review, self.serial, now);
        if let Some(target) = viewers.beat(&self.page, &self.review, now) {
            let token = proof::review_token(&ground.project.secret, &self.review);
            return Ok(format!("{{\"move\": \"/r/{}/{token}?go={target}\"}}", self.review));
        }
        let mut look = FolderLook::take(ground).map_err(Some)?;
        let news = self.look_at(ground, &mut look);
        ground.memory.viewers.kept.look = Some(look);
        news
    }

    /// The news of the bar in what `look` found.
    fn look_at(&mut self, ground: &mut Ground<'_>, look: &mut FolderLook) -> Result<String, Option<Duration>> {
        let Memory { files, list, viewers, .. } = &mut *ground.memory;
        let FolderLook { listing, reviews, has_caught_up, .. } = look;
        // The questions on the pages of an answered review change with no file of
        // the review folder.
        if self.seen.is_some() && !mem::replace(has_caught_up, true) {
            let is_behind = mem::take(&mut viewers.kept.is_behind);
            ground.wakes |=
                if is_behind { list.take_changes(files, iter::once("")) } else { list.catch_up(files, true) };
            if list.is_unlisted() {
                *has_caught_up = false;
                return Err(Some(viewers.kept.hold_back(vec![String::new()])));
            }
        }
        if let Some(news) =
            self.seen.filter(|_| list.version() > 0).and_then(|seen| list.format_news(seen, Some(&self.review)))
        {
            return Ok(format!("{{\"move\": null, \"waiting\": {news}}}"));
        }
        let mut reader = files.read(listing).in_any_case();
        let kept = &viewers.kept;
        let end = self.seen.map(|_| wait_for_end(kept.next_end, reader.now));
        let mut again = [end, self.seen.and_then(|_| kept.read_again()), None, None];
        let is_unread = self.seen.is_some() && list.is_unread();
        let Some(mark) = &self.mark else {
            return Err(self.pause.next(is_unread).or_else(|| find_soonest(again)));
        };
        let review = find_review(reviews, &self.review);
        let is_held = review.is_held(&mut reader);
        if !is_held {
            let present = review.mark(&mut reader);
            if present != mark {
                return Ok(format!("{{\"move\": null, \"changed\": \"{present}\"}}"));
            }
        }
        if let Some(pause) = self.pause.next(is_held || is_unread || review.is_unread(&reader)) {
            return Err(Some(pause));
        }
        again[2] = review.judge_again(&mut reader);
        if let Standing::Open(Some(end)) = reader.standing(&review.name, &self.review) {
            again[3] = Some(wait_for_end(end, reader.now));
        }
        Err(find_soonest(again))
    }
}

impl Check for Bar {
    fn check(&mut self, ground: &mut Ground<'_>) -> News {
        let found = self.find_news(ground);
        let viewers = &mut ground.memory.viewers;
        let news = match found {
            Ok(news) => {
                viewers.release_page(&self.page, self.serial, Instant::now());
                News { bytes: write_answer(news), ends: true, again: None }
            }
            Err(again) => News { again, ..News::default() },
        };
        ground.wakes |= viewers.take_moved();
        news
    }

    fn shows(&self, review: &str) -> bool {
        self.review == review
    }

    /// The page was left or its tab closed.
    fn leave(&mut self, ground: &mut Ground<'_>) {
        let viewers = &mut ground.memory.viewers;
        viewers.drop_page(&self.page, self.serial, Instant::now());
        ground.wakes |= viewers.take_moved();
    }
}

/// The whole answer that holds the JSON `body`, after which the connection ends.
fn write_answer(body: String) -> Vec<u8> {
    let Answer { status, kind, cache, headers, body, .. } = Answer::json(body);
    let mut out = Vec::new();
    let head = Head { status, kind, cache, headers: &headers, length: body.len() as u64, keep_alive: false };
    write_head(&mut out, &head);
    out.extend_from_slice(&body);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::assets::Assets;
    use crate::http::Request;
    use crate::project::{Shared, Table};
    use crate::routes::{Address, Run};
    use crate::session::Sessions;
    #[cfg(windows)]
    use crate::waiting::tests::hold_listing;
    use crate::waiting::tests::{ID, PAGE, make_vault, write as write_file};

    const NOTES: &str = r#"{"notes": [{"id": "n1", "messages": [{"author": "h", "at": "1", "text": "a"}],
        "proposal": {"card_id": "c2", "at": "2"}}], "status": {"state": "done"}, "tour": [{"note": "n1"}]}"#;
    const EVERY_TYPE: [&str; 5] = ["replies", "tour", "answer-state", "status", "move-proposal"];

    /// The read lane of a project with one review of one page.
    struct Desk {
        project: Arc<Shared>,
        memory: Memory,
        wakes: bool,
    }

    impl Desk {
        fn new(name: &str) -> Self {
            let vault = make_vault(&format!("events-{name}"));
            let request = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html", "revisable": true}}"#);
            write_file(&vault, &format!("tmp/review/{ID}.request.json"), &request);
            write_file(&vault, "specs/a.html", "<p>page</p>");
            let project = Arc::new(Shared {
                port: 1,
                secret: "secret".to_string(),
                home: vault.clone(),
                assets: Arc::new(Assets::new(&vault)),
                sessions: Sessions::default(),
                table: Table::default(),
                vault: vault.clone(),
            });
            Self { project, memory: Memory::new(&vault), wakes: false }
        }

        /// Writes the file `suffix` of the review, which the watch then names.
        fn put(&mut self, suffix: &str, text: &str) {
            write_file(&self.project.vault, &format!("tmp/review/{ID}{suffix}"), text);
            self.memory.changed.push(format!("{ID}{suffix}"));
        }

        fn ground(&mut self) -> Ground<'_> {
            Ground { project: &self.project, memory: &mut self.memory, wakes: false }
        }

        fn open(&mut self, run: Run, query: &str) -> Box<dyn Check> {
            let address = Address { id: ID.to_string(), position: "0".to_string(), rest: String::new() };
            let request = Request { query: query.to_string(), ..Request::default() };
            match run(&mut Call { ground: self.ground(), request, address }) {
                Ok(Served::Hold(hold)) => hold.check,
                _ => panic!("the request is not held"),
            }
        }

        /// The text that a check sends, whether the connection ends, and when it
        /// looks again.
        fn check(&mut self, held: &mut Box<dyn Check>) -> (String, bool, Option<Duration>) {
            let mut ground = self.ground();
            let news = held.check(&mut ground);
            self.wakes = ground.wakes;
            (String::from_utf8(news.bytes).unwrap(), news.ends, news.again)
        }

        /// The types of the messages that a check sends.
        fn hear(&mut self, stream: &mut Box<dyn Check>) -> Vec<String> {
            let text = self.check(stream).0;
            let read = |line: &str| Some(loads(line.strip_prefix("data: ")?)?.get("type")?.as_str()?.to_string());
            text.split("\n\n").filter_map(read).collect()
        }

        /// Serves the page with its notes file as it is.
        fn serve_page(&self) {
            let text = fs::read_to_string(self.project.vault.join(format!("tmp/review/{ID}.notes.0.json"))).unwrap();
            self.project.sessions.begin(ID, 0, "", Page::new(Some(&text), loads(&text).as_ref()));
        }
    }

    impl Drop for Desk {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(self.project.vault.parent().unwrap());
        }
    }

    #[test]
    fn a_page_hears_at_its_opening_only_what_it_was_not_served_with() {
        let mut desk = Desk::new("served");
        desk.put(".notes.0.json", NOTES);
        let mut unknown = desk.open(open_stream, "");
        assert_eq!(desk.hear(&mut unknown), EVERY_TYPE);
        assert!(desk.hear(&mut unknown).is_empty());
        desk.serve_page();
        let mut served = desk.open(open_stream, "");
        assert_eq!(desk.hear(&mut served), ["answer-state"]);
        desk.put(".notes.0.json", &NOTES.replace("\"done\"", "\"working\"").replace("c2", "c3"));
        assert_eq!(desk.hear(&mut served), ["status", "move-proposal"]);
    }

    #[test]
    fn a_page_is_told_of_a_note_by_the_id_it_gave_it() {
        let mut desk = Desk::new("renamed");
        let ids = r#""page_ids": {"loadnumber1": {"mine": "n1"}, "": {"old": "n1"}, "loadnumber2": {"n1": "n9"}}, "#;
        desk.put(".notes.0.json", &NOTES.replacen('{', &format!("{{{ids}"), 1));
        for (query, id) in [("view=loadnumber1", "mine"), ("", "old"), ("view=loadnumber3", "n1"), ("view=odd", "old")]
        {
            let mut stream = desk.open(open_stream, query);
            let text = desk.check(&mut stream).0;
            assert!(text.contains(&format!(r#""notes": [{{"id": "{id}""#)), "{query}: {text}");
            let told = format!(r#"{{"type": "move-proposal", "note": "{id}", "card_id": "c2"}}"#);
            assert!(text.contains(&told), "{query}: {text}");
        }
        // The page has another note under this id, which the file does not hold.
        let mut stream = desk.open(open_stream, "view=loadnumber2");
        let text = desk.check(&mut stream).0;
        assert!(!text.contains(r#""id": "n1""#) && !text.contains("move-proposal"), "{text}");
    }

    #[test]
    fn a_page_whose_save_is_at_work_looks_again_after_pauses_that_double_to_1_s() {
        let mut desk = Desk::new("saving");
        desk.put(".notes.0.json", NOTES);
        let session = desk.project.sessions.get(ID, 0, "");
        let mut stream = desk.open(open_stream, "");
        let saving = session.lock().unwrap();
        for pause in [20, 40, 80, 160, 320, 640, 1000, 1000] {
            let looked = desk.check(&mut stream);
            assert_eq!(looked, (String::new(), false, Some(Duration::from_millis(pause))));
        }
        drop(saving);
        assert_eq!(desk.hear(&mut stream), EVERY_TYPE);
        let saving = session.lock().unwrap();
        assert_eq!(desk.check(&mut stream).2, None, "a page with nothing new waits for no save");
        desk.put(".notes.0.json", &NOTES.replace("\"1\"", "\"3\""));
        assert_eq!(desk.check(&mut stream).2, Some(HELD_PAUSE));
        drop(saving);
        assert_eq!(desk.hear(&mut stream), ["replies"]);
    }

    #[test]
    fn a_stream_ends_once_more_than_16_mb_of_replies_passed_it_by() {
        let mut desk = Desk::new("backlog");
        desk.put(".notes.0.json", NOTES);
        let (mut near, mut far) = (desk.open(open_stream, ""), desk.open(open_stream, ""));
        let mut quick = desk.open(open_stream, "");
        for stream in [&mut near, &mut far, &mut quick] {
            desk.check(stream);
        }
        // When the last one is told, 18 MB wait for `far`, and 12 MB for `near`,
        // which hears the first.
        for (step, at) in ["4", "5", "6", "7"].into_iter().enumerate() {
            let text = NOTES
                .replace("\"1\"", &format!("\"{at}\""))
                .replace("\"a\"", &format!("\"{}\"", "x".repeat(6_000_000)));
            desk.put(".notes.0.json", &text);
            assert_eq!(desk.hear(&mut quick), ["replies"]);
            assert!(!desk.check(&mut quick).1);
            if step == 0 {
                assert_eq!(desk.hear(&mut near), ["replies"]);
            }
        }
        assert_eq!(desk.hear(&mut near), ["replies"]);
        assert_eq!(desk.check(&mut far), (String::new(), true, None));
    }

    #[test]
    fn a_status_that_no_file_holds_any_more_is_taken_back() {
        let mut desk = Desk::new("null");
        let mut stream = desk.open(open_stream, "");
        assert_eq!(desk.hear(&mut stream), ["answer-state"]);
        desk.put(".notes.0.json", NOTES);
        assert_eq!(desk.hear(&mut stream), ["replies", "tour", "status", "move-proposal"]);
        desk.put(".notes.0.json", &NOTES.replace("\"status\"", "\"former\""));
        assert!(desk.check(&mut stream).0.contains(r#"{"type": "status", "status": null}"#));
        desk.put(".notes.0.json", &NOTES[..40]);
        assert!(desk.hear(&mut stream).is_empty(), "a file that is not whole says nothing");
    }

    #[test]
    fn a_note_with_no_id_is_told_only_when_the_notes_say_something_else() {
        let mut desk = Desk::new("no-id");
        let notes = NOTES.replace("\"n1\", \"messages\"", "7, \"messages\"");
        desk.put(".notes.0.json", &notes);
        desk.serve_page();
        let (mut one, mut other) = (desk.open(open_stream, ""), desk.open(open_stream, ""));
        assert_eq!(desk.hear(&mut one), ["answer-state"], "the page was served with it");
        assert_eq!(desk.hear(&mut other), ["answer-state"]);
        desk.put(".notes.0.json", &notes.replace("\"1\"", "\"3\""));
        assert_eq!((desk.hear(&mut one), desk.hear(&mut other)), (vec!["replies".into()], vec!["replies".into()]));
        for _ in 0..2 {
            desk.put(".notes.0.json", &notes.replace("\"1\"", "\"3\""));
            assert!(desk.hear(&mut one).is_empty() && desk.hear(&mut other).is_empty());
        }
    }

    #[test]
    fn a_page_whose_notes_file_is_gone_keeps_the_status_it_was_served_with() {
        let mut desk = Desk::new("vanished");
        desk.put(".notes.0.json", NOTES);
        desk.serve_page();
        fs::remove_file(desk.project.vault.join(format!("tmp/review/{ID}.notes.0.json"))).unwrap();
        desk.memory.changed.push(format!("{ID}.notes.0.json"));
        let mut stream = desk.open(open_stream, "");
        assert_eq!(desk.hear(&mut stream), ["answer-state"]);
    }

    #[test]
    fn a_bar_with_a_move_is_answered_with_the_address_that_leads_to_the_new_review() {
        let mut desk = Desk::new("move");
        let mut bar = desk.open(open_live, "page=abcdefgh&at=");
        assert_eq!(desk.check(&mut bar), (String::new(), false, None));
        let arrival = desk.memory.viewers.begin("later", Instant::now(), |review| review == ID);
        let (text, ends, _) = desk.check(&mut bar);
        let token = proof::review_token("secret", ID);
        let body = format!("{{\"move\": \"/r/{ID}/{token}?go=later\"}}");
        assert!(text.starts_with("HTTP/1.1 200 OK\r\n") && text.ends_with(&format!("\r\n\r\n{body}")), "{text}");
        assert!(text.contains(&format!("Content-Length: {}\r\n", body.len())) && ends);
        assert!(desk.wakes, "the arrival is not told that the move was taken");
        assert!(!desk.memory.viewers.step(&arrival, Instant::now()));
    }

    #[test]
    fn an_arrival_is_woken_by_a_bar_that_stays_and_by_no_further_look_of_it() {
        let mut desk = Desk::new("stays");
        let mut bar = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut bar);
        let arrival = desk.memory.viewers.begin("later", Instant::now(), |_| true);
        assert!(desk.check(&mut bar).1);
        let mut again = desk.open(open_live, "page=abcdefgh");
        assert_eq!(desk.check(&mut again), (String::new(), false, None));
        assert!(desk.wakes && desk.memory.viewers.step(&arrival, Instant::now()));
        desk.check(&mut again);
        assert!(!desk.wakes, "a look with nothing new wakes the others");
    }

    #[test]
    fn a_page_with_one_reply_of_more_than_16_mb_hears_it() {
        let mut desk = Desk::new("large");
        desk.put(".notes.0.json", NOTES);
        let (mut one, mut other) = (desk.open(open_stream, ""), desk.open(open_stream, ""));
        desk.check(&mut one);
        desk.check(&mut other);
        let text = format!("\"{}\"", "x".repeat(17_000_000));
        desk.put(".notes.0.json", &NOTES.replace("\"1\"", "\"3\"").replace("\"a\"", &text));
        assert_eq!(desk.hear(&mut one), ["replies"]);
        assert_eq!(desk.hear(&mut other), ["replies"]);
    }

    #[test]
    fn what_is_kept_of_a_review_goes_with_it() {
        let mut desk = Desk::new("gone");
        let mut stream = desk.open(open_stream, "");
        desk.check(&mut stream);
        assert_eq!((desk.memory.viewers.kept.pages.len(), desk.project.sessions.count(ID)), (1, 1));
        desk.put(".closed", "");
        let mut bar = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut bar);
        assert_eq!((desk.memory.viewers.kept.pages.len(), desk.project.sessions.count(ID)), (0, 0));
        assert_eq!(desk.check(&mut stream), ("data: {\"type\": \"finished\"}\n\n".to_string(), true, None));
    }

    /// Opens `path` so that no other program can read it.
    #[cfg(windows)]
    fn hold_file(path: &Path) -> fs::File {
        use std::os::windows::fs::OpenOptionsExt;
        fs::OpenOptions::new().read(true).share_mode(0).open(path).unwrap()
    }

    #[cfg(windows)]
    #[test]
    fn a_new_review_whose_request_is_held_reaches_the_bars_once_it_is_free() {
        let mut desk = Desk::new("held");
        let mut first = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut first);
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={}", desk.memory.list.version()));
        assert_eq!(desk.check(&mut bar).0, "");
        let later = "20261111T090000-abc002";
        let request = format!(r#"{{"id": "{later}", "surface": "web", "file": "specs/a.html"}}"#);
        write_file(&desk.project.vault, &format!("tmp/review/{later}{REQUEST}"), &request);
        let held = hold_file(&desk.project.vault.join(format!("tmp/review/{later}{REQUEST}")));
        desk.memory.changed.push(format!("{later}{REQUEST}"));
        let (text, _, again) = desk.check(&mut bar);
        assert!(text.is_empty() && again.is_some_and(|again| again <= HELD_PAUSE), "{text} {again:?}");
        drop(held);
        std::thread::sleep(HELD_PAUSE);
        let (text, ends, _) = desk.check(&mut bar);
        assert!(text.contains(later) && ends, "{text}");
        assert!(desk.memory.viewers.kept.unread.is_none());
    }

    #[cfg(windows)]
    #[test]
    fn a_question_on_a_held_page_reaches_the_bars_once_it_is_free() {
        let mut desk = Desk::new("page-asked");
        let (vault, other) = (desk.project.vault.clone(), "20261111T090000-abc002");
        let request = format!(r#"{{"id": "{other}", "surface": "web", "file": "specs/b.html", "revisable": true}}"#);
        write_file(&vault, &format!("tmp/review/{other}.request.json"), &request);
        write_file(&vault, &format!("tmp/review/{other}.verdict.json"), r#"{"verdict": "approved"}"#);
        write_file(&vault, "specs/b.html", "<p>page</p>");
        let mut first = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut first);
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={}", desk.memory.list.version()));
        assert_eq!(desk.check(&mut bar).0, "");
        write_file(&vault, "specs/b.html", PAGE);
        let held = hold_file(&vault.join("specs/b.html"));
        desk.memory.changed.push(PAGES.to_string());
        assert_eq!(desk.check(&mut bar), (String::new(), false, Some(HELD_PAUSE)));
        drop(held);
        std::thread::sleep(LOOK_LASTS);
        let (text, ends, _) = desk.check(&mut bar);
        assert!(text.contains(other) && ends, "{text}");
    }

    #[cfg(windows)]
    #[test]
    fn a_review_whose_untaken_answer_is_held_is_not_finished() {
        let mut desk = Desk::new("send-held");
        let old = std::time::SystemTime::now() - Duration::from_secs(25 * 3600);
        desk.put(".verdict.json", &format!(r#"{{"id": "{ID}", "verdict": "approved"}}"#));
        desk.put(".verdict.taken", "");
        for suffix in [".verdict.json", ".verdict.taken"] {
            let file = desk.project.vault.join(format!("tmp/review/{ID}{suffix}"));
            fs::File::options().write(true).open(file).unwrap().set_modified(old).unwrap();
        }
        desk.put(".send.1.json", r#"{"index": 0, "n": 1}"#);
        let mut stream = desk.open(open_stream, "");
        assert!(!desk.check(&mut stream).1, "the untaken answer keeps the review open");
        let held = hold_file(&desk.project.vault.join(format!("tmp/review/{ID}.send.1.json")));
        desk.memory = Memory::new(&desk.project.vault);
        assert_eq!(desk.check(&mut stream), (String::new(), false, Some(HELD_PAUSE)));
        assert_eq!(desk.memory.files.list_open().unwrap().0.len(), 1);
        drop(held);
        std::thread::sleep(LOOK_LASTS);
        assert!(!desk.check(&mut stream).1);
        fs::remove_file(desk.project.vault.join(format!("tmp/review/{ID}.send.1.json"))).unwrap();
        desk.memory.changed.push(format!("{ID}.send.1.json"));
        assert_eq!(desk.hear(&mut stream), ["finished"]);
    }

    #[cfg(windows)]
    #[test]
    fn a_folder_that_a_route_could_not_list_holds_no_page_back() {
        let mut desk = Desk::new("refused");
        let mut stream = desk.open(open_stream, "");
        desk.check(&mut stream);
        let held = hold_listing(desk.memory.files.review_folder());
        let Memory { files, list, .. } = &mut desk.memory;
        assert!(!list.catch_up(files, true) && list.is_unlisted());
        drop(held);
        desk.memory.changed.push("serve.json".to_string());
        desk.put(".notes.0.json", NOTES);
        assert_eq!(desk.hear(&mut stream).first().map(String::as_str), Some("replies"));
        assert!(!desk.memory.list.is_unlisted());
    }

    #[cfg(windows)]
    #[test]
    fn a_reply_in_a_notes_file_that_is_held_is_told_once_it_is_free() {
        let mut desk = Desk::new("notes-held");
        desk.put(".notes.0.json", NOTES);
        let mut stream = desk.open(open_stream, "");
        assert_eq!(desk.hear(&mut stream), EVERY_TYPE);
        desk.put(".notes.0.json", &NOTES.replace("\"1\"", "\"three\"").replace("done", "working"));
        let held = hold_file(&desk.project.vault.join(format!("tmp/review/{ID}.notes.0.json")));
        assert_eq!(desk.check(&mut stream), (String::new(), false, Some(HELD_PAUSE)));
        assert_eq!(desk.check(&mut stream), (String::new(), false, Some(HELD_PAUSE * 2)));
        drop(held);
        std::thread::sleep(LOOK_LASTS);
        assert_eq!(desk.hear(&mut stream), ["replies", "status"]);
    }

    #[test]
    fn an_answer_kept_in_the_notes_takes_a_review_off_the_list_of_the_bars() {
        let mut desk = Desk::new("answered");
        let (vault, other) = (desk.project.vault.clone(), "20261111T090000-abc002");
        let request = format!(r#"{{"id": "{other}", "surface": "web", "file": "specs/b.html", "revisable": true}}"#);
        write_file(&vault, &format!("tmp/review/{other}.request.json"), &request);
        write_file(&vault, &format!("tmp/review/{other}.verdict.json"), r#"{"verdict": "approved"}"#);
        write_file(&vault, "specs/b.html", PAGE);
        let mut first = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut first);
        assert_eq!(desk.memory.list.count(Some(ID)), 1);
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={}", desk.memory.list.version()));
        assert_eq!(desk.check(&mut bar).0, "");
        let notes = format!("{other}.notes.0.json");
        write_file(&vault, &format!("tmp/review/{notes}"), r#"{"answers": {"q1": {"choice": "yes"}}}"#);
        desk.memory.changed.push(notes);
        // A stream that is checked first leaves the list to the bar.
        let mut stream = desk.open(open_stream, "");
        desk.check(&mut stream);
        let (text, ends, _) = desk.check(&mut bar);
        assert!(text.contains(other) && ends && desk.memory.list.count(Some(ID)) == 0, "{text}");
    }

    #[test]
    fn what_a_bar_took_into_its_list_still_reaches_the_open_pages() {
        let mut desk = Desk::new("drawn");
        desk.put(".notes.0.json", NOTES);
        let mut stream = desk.open(open_stream, "");
        desk.check(&mut stream);
        let seen = desk.memory.list.version();
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={seen}"));
        assert_eq!(desk.check(&mut bar).0, "");
        desk.put(".notes.0.json", &NOTES.replace("\"1\"", "\"3\""));
        let other = "20200101-101010-abcdef";
        let request = format!(r#"{{"id": "{other}", "surface": "web", "file": "specs/a.html"}}"#);
        write_file(&desk.project.vault, &format!("tmp/review/{other}.request.json"), &request);
        desk.memory.changed.push(format!("{other}.request.json"));
        for route in crate::bar::ROUTES {
            let address = Address { id: ID.to_string(), position: String::new(), rest: String::new() };
            let request = Request { query: "after=0".to_string(), ..Request::default() };
            let _ = (route.run)(&mut Call { ground: desk.ground(), request, address });
        }
        assert!(desk.memory.list.version() > seen, "no route of the bar took the new review in");
        assert_eq!(desk.hear(&mut stream), ["replies"]);
        let (text, ends, _) = desk.check(&mut bar);
        assert!(ends && text.contains(other), "{text}");
    }

    #[cfg(windows)]
    #[test]
    fn a_review_folder_that_cannot_be_listed_leaves_every_page_as_it_is() {
        let mut desk = Desk::new("unlisted");
        desk.put(".notes.0.json", NOTES);
        let mut stream = desk.open(open_stream, "");
        desk.check(&mut stream);
        let mut first = desk.open(open_live, "page=abcdefgh&at=0");
        let mark = desk.check(&mut first).0;
        let mark = mark.split("\"changed\": \"").nth(1).and_then(|rest| rest.split('"').next()).unwrap().to_string();
        let seen = desk.memory.list.version();
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={seen}&at={mark}"));
        assert_eq!(desk.check(&mut bar).0, "");
        let folder = desk.memory.files.review_folder().to_path_buf();
        let held = hold_listing(&folder);
        desk.put(".notes.0.json", &NOTES.replace("\"1\"", "\"3\""));
        desk.memory.changed.push("other.request.json".to_string());
        assert_eq!(desk.check(&mut stream), (String::new(), false, Some(HELD_PAUSE)));
        let (text, ends, again) = desk.check(&mut bar);
        assert!(text.is_empty() && !ends && again.is_some_and(|again| again <= HELD_PAUSE));
        let mut late = desk.open(open_stream, "");
        assert!(!desk.check(&mut late).1, "a page that opens meanwhile waits");
        std::thread::sleep(HELD_PAUSE);
        let (text, ends, again) = desk.check(&mut stream);
        assert!(text.is_empty() && !ends && again.is_some_and(|again| again <= HELD_PAUSE * 4), "{again:?}");
        assert_eq!((desk.memory.viewers.kept.pages.len(), desk.project.sessions.count(ID)), (1, 1));
        drop(held);
        std::thread::sleep(HELD_PAUSE * 8);
        assert_eq!(desk.hear(&mut stream), ["replies"]);
        assert_eq!(desk.check(&mut bar).0, "");
        assert_eq!(desk.memory.list.version(), seen);
        assert_eq!(desk.hear(&mut late), EVERY_TYPE);
    }

    #[cfg(windows)]
    #[test]
    fn a_page_file_that_is_held_is_compared_again_after_a_pause() {
        let mut desk = Desk::new("page-compared");
        let mut stream = desk.open(open_stream, &format!("page={}", "0f".repeat(32)));
        let held = hold_file(&desk.project.vault.join("specs/a.html"));
        assert_eq!(desk.check(&mut stream).2, Some(HELD_PAUSE));
        drop(held);
        assert!(desk.check(&mut stream).0.ends_with("data: {\"type\": \"page-changed\"}\n\n"));
    }

    #[test]
    fn a_question_added_to_the_page_of_an_answered_review_reaches_the_bars() {
        let mut desk = Desk::new("asked");
        let (vault, other) = (desk.project.vault.clone(), "20261111T090000-abc002");
        let request = format!(r#"{{"id": "{other}", "surface": "web", "file": "specs/b.html", "revisable": true}}"#);
        write_file(&vault, &format!("tmp/review/{other}.request.json"), &request);
        write_file(&vault, &format!("tmp/review/{other}.verdict.json"), r#"{"verdict": "approved"}"#);
        write_file(&vault, "specs/b.html", "<p>page</p>");
        let mut first = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut first);
        let seen = desk.memory.list.version();
        let mut bar = desk.open(open_live, &format!("page=abcdefgh&seen={seen}"));
        assert_eq!(desk.check(&mut bar).0, "");
        write_file(&vault, "specs/b.html", PAGE);
        desk.memory.changed.push(PAGES.to_string());
        let (text, ends, _) = desk.check(&mut bar);
        assert!(text.contains(other) && ends && desk.wakes, "{text}");
    }

    #[test]
    fn a_bar_that_was_closed_takes_no_move() {
        let mut desk = Desk::new("closed");
        let mut bar = desk.open(open_live, "page=abcdefgh");
        desk.check(&mut bar);
        bar.leave(&mut desk.ground());
        let arrival = desk.memory.viewers.begin("later", Instant::now(), |_| true);
        assert!(desk.memory.viewers.step(&arrival, Instant::now()));
        assert_eq!(desk.memory.viewers.count(&arrival), (0, 0));
    }

    #[test]
    fn the_first_field_that_says_something_is_read() {
        let query = "page=&pag%65=a+b%2F&page=c&at";
        assert_eq!(read_field(query, "page").as_deref(), Some("a b/"));
        assert_eq!(read_field(query, "at"), None);
    }

    #[test]
    fn a_page_is_named_only_by_64_lower_case_hex_digits() {
        let hash = "0f".repeat(32);
        assert!(is_hash(&hash));
        for text in [&hash[1..], &hash.to_uppercase(), &hash.replace('f', "g"), &"\u{e9}".repeat(32)] {
            assert!(!is_hash(text), "{text}");
        }
    }
}
