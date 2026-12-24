//! The status of a review: what Compass does with it, and when time alone may
//! change that. The rules are those of `judge` and `gather_facts` in
//! `reviewlib.py`, on the reading of the review folder that `waiting` holds.

use std::borrow::Cow;
use std::collections::HashMap;
use std::ffi::OsString;
use std::path::Path;
use std::rc::Rc;
use std::sync::Arc;
use std::{fs, io};

use crate::project::is_running;
use crate::proof::hex;
use crate::pytext::{parse_iso, parse_time};
use crate::pyvalue::{self, Form, Members, Value, dumps, to_os, write_string};
use crate::review::Next;
use crate::session::{is_true, mark};
use crate::waiting::{
    Meta, Project, Reader, Request, Verdict, beside, format_list, join_words, read_object, read_title, stamp_of,
    stem_of, strip, to_position,
};
use crate::{fault, print};

/// How long Compass may stay silent on a review it took before it reads as
/// stopped.
const STALL_SECONDS: f64 = 600.0;
/// How long a turn reads as running with no event of its session.
const QUIET_SECONDS: f64 = 900.0;
/// When to look again at what the end of a process can change.
const LOOK_SECONDS: f64 = 30.0;
/// How long a session that was just woken reads as running.
const WAKE_SECONDS: f64 = 120.0;
/// The most characters shown of the last words of a turn.
const LAST_WORDS: usize = 240;

/// What Compass does with a review.
#[derive(Clone, Copy, Debug, PartialEq)]
enum State {
    Working,
    Taken,
    Done,
    Stopped,
    HandedOff,
    SessionGone,
    Unheard,
    Rest,
}

impl State {
    fn as_str(self) -> &'static str {
        match self {
            Self::Working => "working",
            Self::Taken => "taken",
            Self::Done => "done",
            Self::Stopped => "stopped",
            Self::HandedOff => "handed_off",
            Self::SessionGone => "session_gone",
            Self::Unheard => "unheard",
            Self::Rest => "rest",
        }
    }
}

/// What became of the answers of a review.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum AnswerState {
    /// None is given, or Compass is done with each.
    Idle,
    /// Nobody has taken one.
    SavedWaiting,
    /// Each is taken, and Compass is not done.
    Taken,
}

impl AnswerState {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::SavedWaiting => "saved_waiting",
            Self::Taken => "taken",
        }
    }
}

/// What the files say of the sends of a review.
#[derive(PartialEq)]
enum Round {
    /// It has none.
    Idle,
    /// One is not answered.
    Open,
    Done,
}

static NULL: Value = Value::Null;

/// A status that Compass wrote on a review.
pub struct Held {
    /// The file that holds it: a notes file as its `status`, or the review's
    /// `.progress.json`.
    file: String,
    body: Arc<Value>,
    in_notes: bool,
}

impl Held {
    fn status(&self) -> &Value {
        if self.in_notes { self.body.get("status").unwrap_or(&NULL) } else { &self.body }
    }

    fn state(&self) -> Option<&str> {
        self.status().get("state").and_then(Value::as_str)
    }
}

/// What a page is told of Compass on a review.
pub enum Shown {
    /// The status as Compass wrote it.
    Held(Held),
    /// What the files say in its place.
    Judged(Value),
}

impl Shown {
    /// The status as an object; `judged` is true in one that no file holds.
    pub fn value(&self) -> &Value {
        match self {
            Self::Held(held) => held.status(),
            Self::Judged(shown) => shown,
        }
    }
}

/// The last turn of a session, as its hooks recorded it.
pub struct Turn {
    running: bool,
    at: f64,
    started_at: Option<f64>,
    prior_started_at: Option<f64>,
    ended_at: Option<f64>,
    /// Whether the session ended or its process no longer runs.
    gone: bool,
    /// The last words of the turn that ended.
    last: String,
}

/// The sessions that one reading of the review folder asked for.
#[derive(Default)]
pub struct Turns {
    /// The session that owns each review, by the name of its request file, empty
    /// for one with none.
    owners: HashMap<String, Rc<str>>,
    records: HashMap<Rc<str>, Option<Rc<Turn>>>,
}

/// The status that Compass wrote last, as `judge` reads it.
struct Status {
    is_working: bool,
    at: Option<f64>,
    after_send: Option<i64>,
    after_answers: Option<i64>,
}

/// What `judge` reads. A number of a send is 0 for none.
struct Facts {
    now: f64,
    status: Option<Status>,
    newest_send: i64,
    taken_send: i64,
    answers: i64,
    taken_answers: i64,
    asks_changes: bool,
    answered_at: Option<f64>,
    /// The time of the newest answer or send.
    asked_at: Option<f64>,
    ended: bool,
    send_taken_at: Option<f64>,
    answer_taken_at: Option<f64>,
    open_notes: bool,
    /// Whether newer reviews hold every document.
    followed: bool,
    /// Whether a turn of the owning session finished what was handed on.
    settled: bool,
    /// The id and title of the review this one waits behind.
    handoff: Option<(String, String)>,
    /// Whether a command that runs waits on the review.
    waiter: bool,
    turn: Option<Rc<Turn>>,
}

/// The words of a status, empty when it has none.
fn read_text(status: &Value) -> &str {
    status.get("text").and_then(Value::as_str).map_or("", strip)
}

/// The number `value` holds, None when it is no integer.
fn read_count(value: Option<&Value>) -> Option<i64> {
    match value? {
        Value::Int(digits) => Some(digits.parse().unwrap_or(if digits.starts_with('-') { i64::MIN } else { i64::MAX })),
        _ => None,
    }
}

/// `value` as Python's `float` takes a number or a truth value.
fn read_seconds(value: Option<&Value>) -> Option<f64> {
    match value? {
        Value::Bool(value) => Some(f64::from(u8::from(*value))),
        Value::Int(digits) => digits.parse().ok(),
        Value::Float(value) => Some(*value),
        _ => None,
    }
}

/// The time an ISO text names, one with no zone read as UTC.
pub fn read_moment(value: Option<&Value>) -> Option<f64> {
    let text = value?.as_str()?;
    let text = text.strip_suffix('Z').map_or(Cow::Borrowed(text), |start| Cow::Owned(format!("{start}+00:00")));
    parse_time(&text).map(|(time, _)| time)
}

/// Whether a note waits on Compass: neither resolved nor deleted, its last
/// message is the human's, or its confidence was set after that message.
fn is_open_note(note: &Value) -> bool {
    let is_set = |key: &str| note.get(key).is_some_and(is_true);
    let Some(last) = note.get("messages").and_then(Value::as_list).and_then(<[Value]>::last) else {
        return false;
    };
    if is_set("resolved") || is_set("deleted") || !matches!(last, Value::Dict(_)) {
        return false;
    }
    last.get("author").and_then(Value::as_str) == Some("human")
        || read_moment(note.get("confidence_at"))
            .zip(read_moment(last.get("at")))
            .is_some_and(|(changed, last)| changed > last)
}

fn newest(times: impl Iterator<Item = Option<f64>>) -> Option<f64> {
    times.flatten().reduce(f64::max)
}

impl Facts {
    /// Whether a `done` status was written after every send and answer handed on.
    fn covers(&self, status: &Status) -> bool {
        status.after_send.is_none_or(|seen| seen >= self.taken_send)
            && status.after_answers.is_none_or(|seen| seen >= self.taken_answers)
    }

    /// Whether the running turn works on this review: Compass wrote a `working`
    /// status during the turn, or the turn is the first one begun after the
    /// newest answer or send. Where the record does not say which turn is the
    /// first, it is one with no turn ended since they were taken.
    fn is_worked_on(&self, turn: &Turn, taken_at: Option<f64>) -> bool {
        let since = turn.started_at.or(turn.ended_at);
        if self.status.as_ref().is_some_and(|status| {
            status.is_working && since.is_none_or(|since| status.at.is_some_and(|at| at >= since))
        }) {
            return true;
        }
        if let (Some(started), Some(asked)) = (turn.started_at, self.asked_at) {
            if started < asked {
                return false;
            }
            if let Some(prior) = turn.prior_started_at {
                return prior < asked;
            }
        }
        taken_at.is_none_or(|taken| turn.ended_at.is_none_or(|ended| ended < taken))
    }

    /// The state of Compass on the review, None where its status says it all, and
    /// the seconds after which time alone may change it. A review that is over
    /// reads `rest` where Compass claims to work.
    fn judge(&self) -> (Option<State>, Option<f64>) {
        let (state, again) = self.judge_work();
        let says_working = || self.status.as_ref().is_some_and(|status| status.is_working);
        if self.ended && (state == Some(State::Working) || (state.is_none() && says_working())) {
            return (Some(State::Rest), None);
        }
        (state, again)
    }

    /// `judge` for a review whether or not it is over.
    fn judge_work(&self) -> (Option<State>, Option<f64>) {
        let look = Some(LOOK_SECONDS);
        let (now, status) = (self.now, self.status.as_ref());
        if self.followed || (self.newest_send == 0 && self.answers == 0) {
            return (None, None);
        }
        let pending = self.newest_send > self.taken_send || self.answers > self.taken_answers;
        if !pending && status.is_some_and(|status| !status.is_working && self.covers(status)) {
            return (None, None);
        }
        if self.handoff.is_some() && !pending {
            return (Some(State::HandedOff), look);
        }
        let turn = self.turn.as_deref();
        let running = turn.is_some_and(|turn| turn.running && now - turn.at < QUIET_SECONDS);
        if pending {
            return match turn {
                None => (None, None),
                Some(_) if self.waiter => (None, look),
                Some(turn) if turn.gone => (Some(State::SessionGone), None),
                Some(_) if running => (None, look),
                Some(_) => (Some(State::Unheard), None),
            };
        }
        let answer_is_last = self.answer_taken_at.unwrap_or(0.0) >= self.send_taken_at.unwrap_or(0.0);
        if self.settled {
            return (Some(if answer_is_last { State::Rest } else { State::Done }), None);
        }
        let taken_at = newest([self.send_taken_at, self.answer_taken_at].into_iter());
        let Some(turn) = turn else {
            let Some(status) = status.filter(|status| status.is_working && self.answers > 0) else {
                return (None, None);
            };
            let since = newest([status.at, self.answered_at, taken_at].into_iter()).unwrap_or(now);
            let left = since + STALL_SECONDS - now;
            return match left > 0.0 {
                true => (None, Some(left)),
                false if self.waiter => (None, look),
                false => (Some(State::Stopped), None),
            };
        };
        if turn.gone {
            return if self.waiter { (None, look) } else { (Some(State::SessionGone), None) };
        }
        if running && self.is_worked_on(turn, taken_at) {
            return (Some(State::Working), look);
        }
        let Some(taken_at) = taken_at else {
            return (None, look.filter(|_| running));
        };
        let ended = if turn.running && !running { Some(turn.at) } else { turn.ended_at };
        if ended.is_none_or(|ended| ended < taken_at) {
            let left = taken_at + STALL_SECONDS - now;
            return match running {
                true => (Some(State::Taken), look),
                false if left > 0.0 => (Some(State::Taken), Some(left)),
                false => (Some(State::Stopped), None),
            };
        }
        let state = match answer_is_last {
            true if self.asks_changes => State::Stopped,
            true => State::Rest,
            false if self.open_notes => State::Stopped,
            false => State::Done,
        };
        (Some(state), None)
    }
}

impl Reader<'_> {
    /// The notes files of the review by the position they name, None for a number
    /// that is no position.
    fn list_notes(&self, name: &str) -> Vec<(Option<usize>, String)> {
        let found = self.listing.numbered(&beside(name, ".notes."));
        found.into_iter().map(|(number, file)| (to_position(&number), file)).collect()
    }

    /// The object of a notes file, which holds a list of notes.
    fn read_notes(&mut self, file: &str) -> Option<Arc<Value>> {
        self.object(file).filter(|body| body.get("notes").is_some_and(|notes| notes.as_list().is_some()))
    }

    /// Each status that a notes file of the review holds, then that of its
    /// `.progress.json`.
    fn list_statuses(&mut self, name: &str) -> Vec<Held> {
        let mut found = Vec::new();
        for (_, file) in self.list_notes(name) {
            if let Some(body) = self.read_notes(&file)
                && matches!(body.get("status"), Some(Value::Dict(_)))
            {
                found.push(Held { file, body, in_notes: true });
            }
        }
        let file = beside(name, ".progress.json");
        if let Some(body) = self.object(&file) {
            found.push(Held { file, body, in_notes: false });
        }
        found
    }

    /// The status of Compass on the review: the first that says it works or is
    /// done.
    fn read_held(&mut self, name: &str) -> Option<Held> {
        self.list_statuses(name).into_iter().find(|held| matches!(held.state(), Some("working" | "done")))
    }

    /// The session that owns the review: the one its `.owner` file names, else
    /// the one that asked for it. Empty when neither is recorded.
    fn read_owner(&mut self, name: &str, request: &Request) -> Rc<str> {
        if let Some(owner) = self.turns.owners.get(name) {
            return Rc::clone(owner);
        }
        let file = beside(name, ".owner");
        let path = self.review.join(to_os(&file));
        let text = self.listing.get(&file).and_then(|_| {
            let read = || {
                fault::tick();
                match fs::read(&path) {
                    Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
                    read => read.map(Some),
                }
            };
            let read = self.read_settled(&file, false, &read);
            self.is_whole &= read.is_ok();
            String::from_utf8(read.ok()??).ok()
        });
        let named = text.map(pyvalue::hold);
        let named = named.as_deref().map(strip).filter(|owner| !owner.is_empty());
        let owner: Rc<str> = named.unwrap_or(&request.session).into();
        self.turns.owners.insert(name.to_string(), Rc::clone(&owner));
        owner
    }

    /// The last turn of `session`, None with no record of one.
    fn read_turn(&mut self, session: &Rc<str>) -> Option<Rc<Turn>> {
        if let Some(turn) = self.turns.records.get(session) {
            return turn.clone();
        }
        let turn = self.load_turn(session).map(Rc::new);
        self.turns.records.insert(Rc::clone(session), turn.clone());
        turn
    }

    fn load_turn(&mut self, session: &str) -> Option<Turn> {
        let is_plain = session.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"_-".contains(&byte));
        if !is_plain || !(1..=100).contains(&session.len()) {
            return None;
        }
        let name = format!("{session}.json");
        let path = self.review.parent()?.join("turns").join(&name);
        let body = self.read_settled(&name, false, &|| read_object(&path));
        let body = body.inspect_err(|_| self.is_whole = false).ok()??;
        let at = read_seconds(body.get("at"))?;
        let state = body.get("state").and_then(Value::as_str);
        let is_dead =
            read_count(body.get("pid")).is_some_and(|pid| pid > 0 && !u32::try_from(pid).is_ok_and(is_running));
        Some(Turn {
            running: state == Some("running") || (state == Some("woken") && self.now - at < WAKE_SECONDS),
            at,
            started_at: read_seconds(body.get("started_at")),
            prior_started_at: read_seconds(body.get("prior_started_at")),
            ended_at: read_seconds(body.get("ended_at")),
            gone: state == Some("closed") || is_dead,
            last: body.get("last").and_then(Value::as_str).unwrap_or_default().to_string(),
        })
    }

    /// Whether a command that runs waits on the review, by its `.waiter.<pid>`
    /// marks.
    fn has_live_waiter(&self, name: &str) -> bool {
        let prefix = beside(name, ".waiter.");
        let mut pids = self.listing.starting(&prefix).map(|file| &file[prefix.len()..]);
        pids.any(|pid| pid.bytes().all(|byte| byte.is_ascii_digit()) && pid.parse().is_ok_and(is_running))
    }

    /// `(id, title)` of the newest review that the same session asked for after
    /// the answer at `answered_at` and that holds a document with no answer.
    fn find_handoff(&mut self, name: &str, request: &Request, answered_at: f64) -> Option<(String, String)> {
        let session = self.read_owner(name, request);
        if session.is_empty() {
            return None;
        }
        let (listing, stamp) = (self.listing, stamp_of(name));
        for other in listing.requests().rev() {
            if stamp_of(other) < stamp {
                break;
            }
            if other == name || listing.get(other).is_none_or(|meta| meta.seconds() < answered_at) {
                continue;
            }
            if let Some(later) = self.request(other)
                && !later.read_only
                && self.read_owner(other, &later) == session
                && !listing.has(&beside(other, ".closed"))
                && !self.is_answered(other, &later)
            {
                let id = stem_of(other);
                return Some((id.to_string(), read_title(&later, id)));
            }
        }
        None
    }

    /// What `judge` reads of the review, whose status of Compass is `held`.
    /// Documents that a newer review holds do not count, nor do the answers and
    /// sends on them.
    fn gather_facts(&mut self, name: &str, request: &Request, held: Option<&Held>) -> Facts {
        let status = held.map(|held| {
            let status = held.status();
            let at = status.get("at").and_then(Value::as_str).and_then(parse_iso);
            Status {
                is_working: held.state() == Some("working"),
                at: at.or_else(|| self.listing.get(&held.file).map(Meta::seconds)),
                after_send: read_count(status.get("after_send")),
                after_answers: read_count(status.get("after_answers")),
            }
        });
        let gone = self.taken_over(name, request);
        let count = request.files.len();
        let is_left = |position: usize| gone.get(position) == Some(&false);
        let mut sends = self.read_sends(name);
        sends.retain(|send| send.position.is_some_and(is_left));
        let mut answers = self.read_answers(name, request);
        answers.files.retain(|answer| match &answer.positions {
            None => gone.contains(&false),
            Some(positions) => positions.iter().any(|&position| is_left(position)),
        });
        let has_changes = (0..count).any(|at| is_left(at) && answers.verdicts[at] == Some(Verdict::Changes));
        let answers = answers.files;
        let answered_at = self.find_last_written(&answers);
        let last_send = sends.last().and_then(|send| self.written_at(&send.file));
        let markers: Vec<Meta> = answers.iter().filter_map(|answer| self.find_marker(&answer.file)).collect();
        let taken: Vec<(i64, Meta)> =
            sends.iter().filter_map(|send| Some((send.number, self.find_marker(&send.file)?))).collect();
        let mut facts = Facts {
            now: self.now,
            status,
            newest_send: sends.last().map_or(0, |send| send.number),
            taken_send: taken.iter().map(|(number, _)| *number).max().unwrap_or(0),
            answers: answers.len() as i64,
            taken_answers: markers.len() as i64,
            asks_changes: has_changes && !answers.is_empty(),
            answered_at,
            asked_at: newest([answered_at, last_send].into_iter()),
            ended: self.has_ended(name),
            send_taken_at: newest(taken.iter().map(|(_, marker)| Some(marker.seconds()))),
            answer_taken_at: newest(markers.iter().map(|marker| Some(marker.seconds()))),
            open_notes: false,
            followed: !gone.contains(&false),
            settled: false,
            handoff: None,
            waiter: false,
            turn: None,
        };
        if sends.is_empty() && answers.is_empty() {
            return facts;
        }
        for (position, file) in self.list_notes(name) {
            if position.is_some_and(is_left)
                && let Some(body) = self.read_notes(&file)
            {
                facts.open_notes |=
                    body.get("notes").and_then(Value::as_list).unwrap_or_default().iter().any(is_open_note);
            }
        }
        facts.waiter = self.has_live_waiter(name);
        facts.settled = self.object(&beside(name, ".settled")).is_some_and(|mark| {
            read_count(mark.get("send")).is_some_and(|send| send >= facts.taken_send)
                && read_count(mark.get("answers")).is_some_and(|answers| answers >= facts.taken_answers)
        });
        if facts.asks_changes {
            facts.handoff = answered_at.and_then(|at| self.find_handoff(name, request, at));
        }
        let owner = self.read_owner(name, request);
        facts.turn = self.read_turn(&owner);
        facts
    }

    /// What a page is told of Compass on the review of the request file `name`,
    /// None when there is nothing to tell, and the seconds after which it may
    /// change with no file changing.
    pub fn judge_status(&mut self, name: &str) -> (Option<Shown>, Option<f64>) {
        let held = self.read_held(name);
        let Some(request) = self.request(name).filter(|request| !request.read_only) else {
            return (held.map(Shown::Held), None);
        };
        let facts = self.gather_facts(name, &request, held.as_ref());
        let (state, again) = facts.judge();
        let shown = match state {
            None => held.map(Shown::Held),
            Some(state) => Some(Shown::Judged(build_judged(state, facts, held.as_ref()))),
        };
        (shown, again)
    }

    /// What the files say of the sends on the documents that no newer review
    /// holds; of a review that is over, on every document.
    fn read_round(&mut self, name: &str, has_ended: bool) -> Round {
        let mut sends = self.read_sends(name);
        if !has_ended
            && !sends.is_empty()
            && let Some(request) = self.request(name)
        {
            let gone = self.taken_over(name, &request);
            sends.retain(|send| send.position.is_none_or(|position| gone.get(position) != Some(&true)));
        }
        let Some(newest) = sends.last().map(|send| send.number) else {
            return Round::Idle;
        };
        let marker = |number: i64| {
            let mut named = sends.iter().filter(|send| send.number == number);
            named.find_map(|send| self.find_marker(&send.file))
        };
        let handed = sends.iter().map(|send| send.number).filter(|&number| marker(number).is_some()).max();
        let markers =
            [handed.filter(|&number| number > 0), Some(newest)].map(|number| Some((number?, marker(number?))));
        // Whether a `done` status was written after the send was handed on.
        let statuses = self.list_statuses(name);
        let is_answered = |(number, marker): (i64, Option<Meta>)| {
            statuses.iter().filter(|held| held.state() == Some("done")).any(|held| {
                match read_count(held.status().get("after_send")) {
                    Some(seen) => seen >= number,
                    None => marker.is_some_and(|marker| {
                        self.listing.get(&held.file).is_none_or(|written| written.follows(marker))
                    }),
                }
            })
        };
        if markers.into_iter().flatten().all(is_answered) { Round::Done } else { Round::Open }
    }

    /// Whether Compass has a send to answer. A review on which it stopped, waits
    /// on another review or cannot be reached leaves the human free.
    pub fn compass_works(&mut self, name: &str) -> bool {
        let has_ended = self.has_ended(name);
        let round = self.read_round(name, has_ended);
        let Some(request) = self.request(name).filter(|request| !has_ended && !request.read_only) else {
            return round == Round::Open;
        };
        if round == Round::Idle {
            return false;
        }
        let held = self.read_held(name);
        match self.gather_facts(name, &request, held.as_ref()).judge().0 {
            None => round == Round::Open,
            Some(state) => matches!(state, State::Working | State::Taken),
        }
    }

    /// What became of the answers of the review of the request file `name`.
    pub fn read_answer_state(&mut self, name: &str) -> AnswerState {
        let Some(request) = self.request(name) else {
            return AnswerState::Idle;
        };
        let answers = self.read_answers(name, &request).files;
        if answers.is_empty() || self.has_ended(name) {
            return AnswerState::Idle;
        }
        let mut last: Option<Meta> = None;
        for answer in &answers {
            let Some(marker) = self.find_marker(&answer.file) else {
                return AnswerState::SavedWaiting;
            };
            last = last.filter(|last| last.follows(marker)).or(Some(marker));
        }
        // A `working` status keeps the count of the answers that a `done` one covered.
        let covers = |held: &Held| {
            let is_done = held.state() == Some("done");
            match read_count(held.status().get(if is_done { "after_answers" } else { "answers_done" })) {
                Some(seen) => seen >= answers.len() as i64,
                None => {
                    let written = self.listing.get(&held.file);
                    is_done && written.zip(last).is_some_and(|(written, last)| written.follows(last))
                }
            }
        };
        let statuses = self.list_statuses(name);
        if statuses.iter().any(covers) { AnswerState::Idle } else { AnswerState::Taken }
    }

    /// The words of Compass's `working` status of the review, empty when it has
    /// none; None when Compass reports no work under way. Of a review that is
    /// over, the status is the one its files hold.
    pub fn working_text(&mut self, name: &str) -> Option<String> {
        let shown =
            if self.has_ended(name) { self.read_held(name).map(Shown::Held) } else { self.judge_status(name).0 };
        let shown = shown.as_ref()?.value();
        (shown.get("state").and_then(Value::as_str) == Some("working")).then(|| read_text(shown).to_string())
    }

    /// 16 hex digits that change with what the bar of the review shows of it, or
    /// `gone` when its request cannot be read.
    pub fn mark_bar(&mut self, name: &str) -> String {
        let Some(request) = self.request(name) else {
            return "gone".to_string();
        };
        let mut out = String::new();
        write_shown(&mut out, self.judge_status(name).0.as_ref());
        write_verdicts(&mut out, &self.read_answers(name, &request).verdicts);
        if self.has_ended(name) {
            write_next(&mut out, &self.next_version(name, &request));
        } else {
            out.push_str(if self.compass_works(name) { "works" } else { "rests" });
            out.push_str(self.read_answer_state(name).as_str());
            write_open(&mut out, self.open_questions(name, &request, 0..request.files.len()).as_deref());
        }
        let digest = mark(&out);
        hex(&digest[..8])
    }
}

/// The status of a page for `state`, which `facts` gave.
fn build_judged(state: State, facts: Facts, held: Option<&Held>) -> Value {
    let status = held.map(Held::status);
    let text = status.map_or("", read_text);
    // A status holds its step only while Compass works.
    let step = |key: &str| {
        let step = status.filter(|_| held.and_then(Held::state) == Some("working")).and_then(|status| status.get(key));
        step.and_then(|step| pyvalue::loads(&dumps(step, Form::Line)?)).unwrap_or(Value::Null)
    };
    let mut shown = Members::default();
    let mut set = |key: &str, value: Value| shown.insert(key.to_string(), value);
    set("state", Value::Str(state.as_str().to_string()));
    set("text", Value::Str(text.to_string()));
    set("step", step("step"));
    set("of", step("of"));
    set("after_send", Value::Int(facts.newest_send.to_string().into()));
    set("after_answers", Value::Int(facts.answers.to_string().into()));
    set("judged", Value::Bool(true));
    if matches!(state, State::Stopped | State::SessionGone | State::HandedOff) {
        let last = match facts.turn {
            Some(turn) if text.is_empty() => cut_words(&join_words(&turn.last)),
            _ => text.to_string(),
        };
        set("last", Value::Str(last));
    }
    if let (State::HandedOff, Some((id, title))) = (state, facts.handoff) {
        set("waiting_on", Value::Str(id));
        set("title", Value::Str(title));
    }
    Value::Dict(shown)
}

/// The first `LAST_WORDS` characters of `text`.
fn cut_words(text: &str) -> String {
    let mut chars = text.char_indices();
    for _ in 0..LAST_WORDS {
        // A `NUL` and the character after it are one character of a held string.
        if chars.next().is_some_and(|(_, c)| c == '\0') {
            chars.next();
        }
    }
    text[..chars.offset()].to_string()
}

/// What a page says of a `shown` status that waits on the human, from `words`,
/// the object of `words.json`; None for any other status.
pub fn word_status(shown: &Value, words: &Value) -> Option<String> {
    let state = shown.get("state")?.as_str()?;
    let words = words.get("waiting_states")?.get(state)?.as_str()?;
    let part = |key: &str| shown.get(key).and_then(Value::as_str).unwrap_or_default();
    if state == State::HandedOff.as_str() {
        return Some(words.replace("{title}", part("title").trim_end_matches('.')));
    }
    let last = part("last");
    Some(if last.is_empty() { words.to_string() } else { format!("{words} Last words: {last}") })
}

/// The project that the arguments `<vault> --now <seconds>` name, for whose rules
/// it is that time.
pub fn open_at(args: &[OsString]) -> Option<Project> {
    let [vault, flag, now] = args else {
        return None;
    };
    let now: f64 = now.to_str()?.parse().ok()?;
    (flag == "--now").then(|| Project::open(Path::new(vault)).at(now))
}

/// `parity status <vault> --now <seconds>`: what this module and `review` say of
/// each request file of the vault.
pub fn print_statuses(args: &[OsString]) -> Option<io::Result<()>> {
    let mut project = open_at(args)?;
    let listing = match project.list_folder() {
        Ok(listing) => listing,
        Err(error) => return Some(Err(error)),
    };
    let mut reader = project.read(&listing);
    let entries: Vec<String> = listing.requests().map(|name| format_entry(&mut reader, name)).collect();
    Some(print(&format_list(&entries, |out, entry| out.push_str(entry))))
}

fn format_entry(reader: &mut Reader<'_>, name: &str) -> String {
    let request = reader.request(name);
    let request = request.as_deref();
    let mut out = String::from("{\"id\":");
    write_string(&mut out, stem_of(name));
    let (shown, again) = reader.judge_status(name);
    out.push_str(",\"shown\":");
    write_shown(&mut out, shown.as_ref());
    out.push_str(&format!(
        ",\"again\":{},\"answer\":\"{}\",\"works\":{},\"mark\":\"{}\",\"open\":",
        again.map_or_else(|| "null".to_string(), |seconds| seconds.to_string()),
        reader.read_answer_state(name).as_str(),
        reader.compass_works(name),
        reader.mark_bar(name),
    ));
    let open = request.and_then(|request| reader.open_questions(name, request, 0..request.files.len()));
    write_open(&mut out, open.as_deref());
    out.push_str(",\"verdicts\":");
    let verdicts = request.map(|request| reader.read_answers(name, request).verdicts);
    write_verdicts(&mut out, &verdicts.unwrap_or_default());
    out.push_str(",\"next\":");
    write_next(&mut out, &request.map_or(Next::Never, |request| reader.next_version(name, request)));
    out + "}"
}

fn write_shown(out: &mut String, shown: Option<&Shown>) {
    let shown = shown.and_then(|shown| dumps(shown.value(), Form::Sorted));
    out.push_str(shown.as_deref().unwrap_or("null"));
}

fn write_open(out: &mut String, open: Option<&[(usize, Vec<String>)]>) {
    match open {
        None => out.push_str("null"),
        Some(open) => {
            let lists = open.iter().map(|(at, ids)| (*at, format_list(ids, |out, id| write_string(out, id))));
            write_members(out, lists);
        }
    }
}

fn write_verdicts(out: &mut String, verdicts: &[Option<Verdict>]) {
    let held = verdicts.iter().enumerate().filter_map(|(at, verdict)| Some((at, (*verdict)?)));
    write_members(out, held.map(|(at, verdict)| (at, format!("\"{}\"", verdict.as_str()))));
}

fn write_next(out: &mut String, next: &Next) {
    match next {
        Next::Never => out.push_str("null"),
        Next::Awaited => out.push_str("{\"id\":null}"),
        Next::Ready(id) => {
            out.push_str("{\"id\":");
            write_string(out, id);
            out.push('}');
        }
    }
}

/// Appends an object of `members`, a position and its value in JSON.
fn write_members(out: &mut String, members: impl Iterator<Item = (usize, String)>) {
    out.push('{');
    for (nth, (position, value)) in members.enumerate() {
        let comma = if nth > 0 { "," } else { "" };
        out.push_str(&format!("{comma}\"{position}\":{value}"));
    }
    out.push('}');
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pyvalue::loads;
    use crate::waiting::REQUEST;
    use crate::waiting::tests::{ID, make_vault, write};

    #[test]
    fn a_status_that_waits_on_the_human_is_worded_from_the_asset_folder() {
        let words = loads(include_str!("../assets/words.json")).unwrap();
        let word = |shown: &str| word_status(&loads(shown).unwrap(), &words);
        assert_eq!(word(r#"{"state": "stopped", "last": ""}"#).as_deref(), Some("Compass stopped."));
        let last = word(r#"{"state": "stopped", "last": "All written."}"#);
        assert_eq!(last.as_deref(), Some("Compass stopped. Last words: All written."));
        let other = word(r#"{"state": "handed_off", "last": "Done.", "title": "The plan.."}"#);
        assert_eq!(other.as_deref(), Some("Waiting for your answer in The plan."));
        assert!(word(r#"{"state": "session_gone"}"#).is_some() && word(r#"{"state": "unheard"}"#).is_some());
        for state in ["working", "taken", "done", "rest"] {
            assert_eq!(word(&format!(r#"{{"state": "{state}", "last": "x"}}"#)), None, "{state}");
        }
        assert_eq!(word("null"), None);
    }

    #[test]
    fn the_last_words_are_cut_by_the_characters_python_counts() {
        let held = "\0\0".repeat(LAST_WORDS + 1);
        assert_eq!(cut_words(&held).len(), 2 * LAST_WORDS);
        assert_eq!(cut_words(&"\u{1f33f}".repeat(LAST_WORDS + 1)).chars().count(), LAST_WORDS);
        assert_eq!(cut_words("short"), "short");
    }

    #[test]
    fn a_time_with_no_zone_is_read_as_utc() {
        let read = |text: &str| read_moment(Some(&Value::Str(text.to_string())));
        assert_eq!(read("2026-12-24T10:00:00"), read("2026-12-24T10:00:00Z"));
        assert_eq!(read("2026-12-24"), read("2026-12-24T00:00:00+00:00"));
        assert_eq!(read("2026-12-24Z"), read("2026-12-24"));
        assert_eq!(read("2026-12-24T10:00:00.5"), read("2026-12-24T10:00:00.500Z"));
        assert_eq!(read("2026-12-24T10"), read("2026-12-24T10:00:00Z"));
        assert_eq!(read("2026-12-24T10:00:00+02:00"), read("2026-12-24T08:00:00"));
        assert!(read("2026-12-24").is_some());
        for text in [
            "",
            "soon",
            "2026-12-24T10:00:00 ",
            "2026-12-24T10:00:00.",
            "2026-12-24T10:00:00x",
            "2026-12-24T10:20:304",
            "2026-12-24T10:204",
            "2026-12-24T",
            "2026-12-24T102",
        ] {
            assert_eq!(read(text), None, "{text:?}");
        }
    }

    #[test]
    fn the_working_text_is_that_of_the_judged_status_and_of_the_stored_one_once_the_review_is_over() {
        let vault = make_vault("working");
        let put = |suffix: &str, text: &str| write(&vault, &format!("tmp/review/{ID}.{suffix}"), text);
        let read = |now: f64| {
            let mut project = Project::open(&vault).at(now);
            let listing = project.list_folder().unwrap();
            project.read(&listing).working_text(&format!("{ID}{REQUEST}"))
        };
        let now = parse_iso("2026-12-24T10:00:00Z").unwrap();
        put("request.json", &format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.md", "revisable": true}}"#));
        assert_eq!(read(now), None);
        put("verdict.json", &format!(r#"{{"id": "{ID}", "verdict": "changes", "at": "2026-12-24T10:00:00Z"}}"#));
        put("verdict.taken", "");
        put("progress.json", r#"{"state": "working", "text": " Words ", "at": "2026-12-24T10:00:00Z"}"#);
        // The marker has the time of this run, so the work is judged from then on.
        let marker = Meta::look(&vault.join(format!("tmp/review/{ID}.verdict.taken"))).unwrap().seconds();
        let now = now.max(marker);
        assert_eq!(read(now + 1.0).as_deref(), Some("Words"));
        assert_eq!(read(now + STALL_SECONDS), None, "it stopped");
        put("closed", "");
        assert_eq!(read(now + STALL_SECONDS).as_deref(), Some("Words"), "the stored status of one that is over");
        put("progress.json", r#"{"state": "working"}"#);
        assert_eq!(read(now).as_deref(), Some(""));
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
