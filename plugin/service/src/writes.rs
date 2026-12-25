//! What a page and the bar send, saved: the messages of a page, a verdict, a
//! Finish and a Close. The rules are those of `save_message` in `reviewserve.py`
//! and of the writers in `reviewlib.py`. Each but a Close holds the
//! review's answer lock from the look at whether the review is over to its last
//! write, so none meets a Finish; the lock of a notes file is taken after it, and
//! that of the sends last.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};
use std::{fs, mem};

use crate::assets::Assets;
use crate::locks::{Fault, LOCK_TIME, REST, TRIES, name_of, refusal, take_turn, write_new, write_whole};
use crate::pages::UNLISTED;
use crate::pytext::read_number;
use crate::pyvalue::{self, Form, Members, Value, codes, dumps, loads_strict, write_string};
use crate::review::{page_fields, word_open_questions};
use crate::routes::{Access, Body, Call, Lane, Route, Run, Served, Shape};
use crate::server::Answer;
use crate::session::{Mark, Page, hold_within, is_true, is_view, message_key, page_ids};
use crate::status::read_moment;
use crate::waiting::{
    Listing, Project, Reader, Request, Verdict, beside, holds_notes, is_absence, join_words, read_object as read_file,
    strip, word_missing, word_unread,
};
use crate::{fault, order, record};

/// The most bytes of a body that holds notes or a record, and of the others.
const TEXT_BODY: u64 = 4 * 1024 * 1024;
const BAR_BODY: u64 = 1024 * 1024;
/// The most lists and objects of a body inside one another: Python writes a file
/// of fewer than a thousand.
const MAX_DEPTH: usize = 500;

const fn row(method: &'static str, shape: Shape, lane: Lane, body: Body, run: Run) -> Route {
    Route { method, shape, access: Access::Token, lane, body, run }
}

pub const ROUTES: &[Route] = &[
    row("POST", Shape::Page("message"), Lane::Write, Body::Open(TEXT_BODY), |call| answer(take_message(call))),
    row("POST", Shape::Bar("verdict"), Lane::Write, Body::Open(BAR_BODY), |call| answer(take_verdict(call))),
    row("POST", Shape::Bar("done"), Lane::Write, Body::Open(BAR_BODY), |call| answer(take_done(call))),
    row("POST", Shape::Bar("close"), Lane::Write, Body::Open(BAR_BODY), |call| answer(take_close(call))),
    row("POST", Shape::Bar("record"), Lane::Write, Body::Open(TEXT_BODY), |call| answer(record::save(call))),
    row("GET", Shape::Bar("record"), Lane::Read, Body::None, |call| answer(record::load(call))),
];

/// The answer of a route, from the JSON of its body or from why there is none.
#[inline(never)]
fn answer(made: Result<String, Fault>) -> Result<Served, Answer> {
    match made {
        Ok(body) => Ok(Served::Answer(Answer::json(body))),
        Err(fault) => Err(Answer::refusal_with(fault.status, &fault.words)),
    }
}

pub fn refuse<T>(status: u16, words: &str) -> Result<T, Fault> {
    Err(refusal(status, words))
}

fn as_text(text: &str) -> Value {
    Value::Str(text.to_string())
}

fn as_number(number: u64) -> Value {
    Value::Int(number.to_string().into())
}

/// Sets the member `key`: one that is held keeps its place.
#[inline(never)]
fn set(members: &mut Members, key: &str, value: Value) {
    members.insert(key.to_string(), value);
}

/// `set` of a text.
#[inline(never)]
fn set_text(members: &mut Members, key: &str, text: &str) {
    set(members, key, as_text(text));
}

/// The items of the list that the member `key` of `value` is.
#[inline(never)]
fn list_of<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value.get(key).and_then(Value::as_list).unwrap_or_default()
}

/// The members of the object that `json`, a text of this module, writes.
fn make_members(json: &str) -> Members {
    match pyvalue::loads(json) {
        Some(Value::Dict(ref mut members)) => mem::take(members),
        _ => Members::default(),
    }
}

/// The text of the member `key` of `value`.
#[inline(never)]
pub fn read_named<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    value.get(key).and_then(Value::as_str)
}

// -- what a request is for ----------------------------------------------------

/// The name of the request file of the review `id`, and its request.
pub fn find_review(reader: &mut Reader<'_>, id: &str) -> Result<(String, Arc<Request>), Fault> {
    reader.find(id).map_err(|why| {
        let (status, words) = word_missing(why);
        refusal(status, &words)
    })
}

/// The review folder as it is now.
pub fn list_folder(files: &Project) -> Result<Listing, Fault> {
    files.list_folder().map_err(|_| refusal(503, UNLISTED))
}

/// `find_review` of a review that is not over, as a reading of its own finds it.
/// A file that says so is waited for while it is held.
pub fn find_open(files: &mut Project, id: &str) -> Result<(String, Arc<Request>), Fault> {
    let mut found = None;
    decide(files, &mut |reader| {
        let (name, request) = find_review(reader, id)?;
        let ended = refuse_ended(reader, &name);
        refuse_unread(reader)?;
        found = Some((name, request));
        ended
    })?;
    found.ok_or_else(|| refusal(404, "no such review"))
}

/// `find_open` of the review that a page or the bar answers, which is no page to
/// read; its request with the name of its file, and the body that was sent.
pub fn open_answered(call: &mut Call<'_>) -> Result<(String, Arc<Request>, Vec<u8>), Fault> {
    let (name, request) = find_open(&mut call.ground.memory.files, &call.address.id)?;
    refuse_reading(&request)?;
    Ok((name, request, mem::take(&mut call.request.body)))
}

/// Refuses a write to a page to read.
fn refuse_reading(request: &Request) -> Result<(), Fault> {
    if request.read_only { refuse(409, "This page is for reading; there is nothing to answer.") } else { Ok(()) }
}

fn refuse_ended(reader: &mut Reader<'_>, name: &str) -> Result<(), Fault> {
    if reader.has_ended(name) { refuse(410, "the review is closed") } else { Ok(()) }
}

/// How often a decision looks at the folder when each look had to wait for a file.
const LOOKS: u32 = 5;

/// Runs `act` on a reading of the review folder that decides from files which
/// could be read, and again when it was refused after a wait for one: the refusal
/// may come of a listing made before the wait.
fn decide(files: &mut Project, act: &mut dyn FnMut(&mut Reader<'_>) -> Result<(), Fault>) -> Result<(), Fault> {
    let mut left = LOOKS;
    loop {
        let listing = list_folder(files)?;
        let mut reader = files.read(&listing);
        reader.decide(true);
        let done = act(&mut reader);
        left -= 1;
        if done.is_ok() || reader.waited.is_none() {
            return done;
        }
        if reader.unread.is_some() || left == 0 {
            return refuse_unread(&reader).and(done);
        }
    }
}

/// `decide` under the answer lock of the review of the request file `name`, once
/// it is seen that the review is not over. `act` gives the body of the answer. It
/// begins on a folder that nothing was waited for since it was listed; without
/// `is_deciding` it reads the files as they are at once, and so runs once unless
/// it notes a wait of its own.
pub fn answer_review(
    files: &mut Project,
    name: &str,
    is_deciding: bool,
    act: &mut dyn FnMut(&mut Reader<'_>) -> Result<String, Fault>,
) -> Result<String, Fault> {
    let _turn = take_turn(&files.review_folder().join(beside(name, ".answer")))?;
    let mut body = String::new();
    decide(files, &mut |reader| {
        let ended = refuse_ended(reader, name);
        refuse_unread(reader)?;
        ended?;
        reader.decide(is_deciding);
        body = act(reader)?;
        Ok(())
    })?;
    Ok(body)
}

/// Refuses a decision for which a file of the review could not be read, or was
/// waited for since the folder was listed; it goes before each write.
pub fn refuse_unread(reader: &Reader<'_>) -> Result<(), Fault> {
    match reader.unread.as_ref().or(reader.waited.as_ref()) {
        Some(why) => Err(Fault::refused(word_unread(why))),
        None => Ok(()),
    }
}

/// What a request that names no position is told.
pub const POSITION: &str = "document is the position of a listed document, a whole number";

/// The position that 1 to 6 digits write.
pub fn read_digits(text: &[u8]) -> Option<usize> {
    let is_position = (1..=6).contains(&text.len()) && text.iter().all(u8::is_ascii_digit);
    std::str::from_utf8(text).ok().filter(|_| is_position)?.parse().ok()
}

/// The position of the listed document that `body` names.
pub fn read_position(body: &Value, request: &Request) -> Result<usize, Fault> {
    match body.get("document").filter(|position| position.is_int()) {
        None => refuse(400, POSITION),
        Some(position) => match position.as_position().filter(|&position| position < request.files.len()) {
            None => refuse(404, "the review has no such document"),
            Some(position) => Ok(position),
        },
    }
}

/// Whether more than `MAX_DEPTH` lists and objects of `text` are open at once.
fn is_too_deep(text: &str) -> bool {
    let (mut depth, mut in_string, mut is_escaped) = (0_usize, false, false);
    text.bytes().any(|byte| {
        match byte {
            _ if is_escaped => is_escaped = false,
            b'\\' => is_escaped = in_string,
            b'"' => in_string = !in_string,
            _ if in_string => {}
            b'[' | b'{' => depth += 1,
            b']' | b'}' => depth = depth.saturating_sub(1),
            _ => {}
        }
        depth > MAX_DEPTH
    })
}

/// The value that the bytes of a body hold.
fn read_body(body: Vec<u8>) -> Result<Value, Fault> {
    fault::pause();
    let text = std::str::from_utf8(&body).ok().filter(|text| !is_too_deep(text));
    text.and_then(loads_strict).ok_or_else(|| refusal(400, "the body is not JSON"))
}

/// The object in `body`, which holds no member outside `keys` and, with
/// `is_exact`, each of them.
pub fn read_object(body: Vec<u8>, keys: &[&str], is_exact: bool) -> Result<Value, Fault> {
    let body = read_body(body)?;
    match &body {
        Value::Dict(members)
            if members.iter().all(|(key, _)| keys.contains(&key.as_str()))
                && (!is_exact || members.len() == keys.len()) =>
        {
            Ok(body)
        }
        _ => refuse(400, &format!("the body is an object holding {} only", keys.join(", "))),
    }
}

// -- the notes file -----------------------------------------------------------

/// The document whose page sends a message.
struct Document<'a> {
    review: &'a Path,
    id: &'a str,
    position: usize,
    file: &'a str,
}

impl Document<'_> {
    fn notes_path(&self) -> PathBuf {
        self.review.join(format!("{}.notes.{}.json", self.id, self.position))
    }

    /// Names this document in a file about it.
    fn mark(&self, body: &mut Members) {
        set_text(body, "id", self.id);
        set(body, "index", as_number(self.position as u64));
        set_text(body, "file", self.file);
    }
}

fn refuse_not_whole(path: &Path) -> Fault {
    Fault::refused(format!("{} is absent or not yet whole", name_of(path)))
}

/// The object of the notes file `path`, None for one that is not there. A file
/// that another writer has not finished, or holds, is read again for a second.
fn read_notes(path: &Path) -> Result<Option<Value>, Fault> {
    fault::tick();
    if !path.try_exists()? {
        fault::pause();
        return Ok(None);
    }
    for left in (0..TRIES).rev() {
        if let Ok(Some(body)) = read_file(path)
            && holds_notes(&body)
        {
            return Ok(Some(body));
        }
        if left > 0 {
            fault::rest(REST);
        }
    }
    Err(refuse_not_whole(path))
}

/// Reads the notes file of `document` in its turn, lets `change` change what it
/// holds, writes it, and looks that it is there whole.
fn change_notes(
    document: &Document<'_>,
    change: &mut dyn FnMut(&mut Members) -> Result<(), Fault>,
) -> Result<(), Fault> {
    let path = document.notes_path();
    let _turn = take_turn(&path)?;
    let mut body = make_members(
        r#"{"id": null, "index": null, "file": null, "notes": [], "draft": "", "status": null, "tour": []}"#,
    );
    if let Some(Value::Dict(held)) = &mut read_notes(&path)? {
        for (key, value) in held.take() {
            body.insert(key, value);
        }
    }
    document.mark(&mut body);
    change(&mut body)?;
    let text = write_json(&Value::Dict(body))?;
    write_whole(&path, &text)?;
    fault::tick();
    let held = fs::read(&path);
    fault::pause();
    match held {
        Ok(held) if held == text.as_bytes() => Ok(()),
        // It is stored, whether or not it can be read back.
        Err(error) if !is_absence(&error) => Ok(()),
        _ => read_notes(&path)?.map(drop).ok_or_else(|| refuse_not_whole(&path)),
    }
}

/// `value` as a review file holds it.
fn write_json(value: &Value) -> Result<String, Fault> {
    let words = "the text holds a character that cannot be stored (surrogates not allowed)";
    dumps(value, Form::Indented).ok_or_else(|| Fault::refused(words.into()))
}

/// `write_json` of the object of `members`, which stays with its owner.
fn write_members(members: &mut Members) -> Result<String, Fault> {
    let mut object = Value::Dict(mem::take(members));
    let text = write_json(&object);
    if let Value::Dict(held) = &mut object {
        *members = mem::take(held);
    }
    text
}

/// The list that the member `key` is, empty when it is none.
fn take_list(members: &mut Members, key: &str) -> Vec<Value> {
    match members.get_mut(key) {
        Some(Value::List(items)) => mem::take(items),
        _ => Vec::new(),
    }
}

/// The object that the member `key` is, empty when it is none.
fn take_object(members: &mut Members, key: &str) -> Members {
    match members.get_mut(key) {
        Some(Value::Dict(held)) => mem::take(held),
        _ => Members::default(),
    }
}

/// The time now, by `format_time`.
fn format_now() -> String {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    format_time(now.as_micros() as i64)
}

/// The time `micros`, in microseconds since the epoch, as Python's
/// `isoformat(timespec="microseconds")` writes it in UTC.
fn format_time(micros: i64) -> String {
    let (seconds, micros) = (micros.div_euclid(1_000_000), micros.rem_euclid(1_000_000));
    let (days, second) = (seconds.div_euclid(86_400), seconds.rem_euclid(86_400));
    // Counted from 0000-03-01, so that a leap day ends its year.
    let days = days + 719_468;
    let (era, of_era) = (days.div_euclid(146_097), days.rem_euclid(146_097));
    let year = (of_era - of_era / 1460 + of_era / 36_524 - of_era / 146_096) / 365;
    let of_year = of_era - (365 * year + year / 4 - year / 100);
    let month = (5 * of_year + 2) / 153;
    let day = of_year - (153 * month + 2) / 5 + 1;
    let month = if month < 10 { month + 3 } else { month - 9 };
    let year = year + era * 400 + i64::from(month <= 2);
    let (hour, minute, second) = (second / 3600, second / 60 % 60, second % 60);
    format!("{year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}.{micros:06}+00:00")
}

// -- the notes of a page ------------------------------------------------------

fn id_of(note: &Value) -> Option<&str> {
    read_named(note, "id")
}

/// When a message was written, in microseconds since the epoch; None and the text
/// of its time for one whose time cannot be read, which comes before the others.
fn read_time(message: &Value) -> (Option<i64>, String) {
    let at = message.get("at");
    match (read_moment(at), at) {
        (Some(seconds), _) => (Some((seconds * 1e6).round() as i64), String::new()),
        (None, Some(Value::Str(text))) => (None, text.clone()),
        (None, Some(at)) if is_true(at) => (None, dumps(at, Form::Line).unwrap_or_default()),
        _ => (None, String::new()),
    }
}

/// A copy of `value`.
fn copy(value: &Value) -> Value {
    dumps(value, Form::Line).and_then(|text| pyvalue::loads(&text)).unwrap_or(Value::Null)
}

/// Adds to `messages` those of `others` that it does not hold, and puts all but
/// the ones that `removed` names in the order of their times.
fn merge_messages(messages: &mut Vec<Value>, others: &[Value], removed: &HashSet<Mark>) {
    let (mut seen, mut timed) = (HashSet::new(), Vec::new());
    for message in mem::take(messages) {
        if matches!(message, Value::Dict(_)) {
            let key = message_key(&message);
            if removed.contains(&key) {
                continue;
            }
            seen.insert(key);
        }
        timed.push((read_time(&message), message));
    }
    for message in others {
        if matches!(message, Value::Dict(_)) {
            let key = message_key(message);
            if !removed.contains(&key) && seen.insert(key) {
                timed.push((read_time(message), copy(message)));
            }
        }
    }
    order::sort_by(&mut timed, |(one, _), (other, _)| one.cmp(other));
    timed.into_iter().for_each(|(_, message)| messages.push(message));
}

/// The messages that the notes name as removed, each once as its author and its
/// time, with their keys.
fn read_removed(notes: [&Value; 2]) -> (Vec<Value>, HashSet<Mark>) {
    let (mut found, mut keys) = (Vec::new(), HashSet::new());
    for note in notes {
        for entry in list_of(note, "removed") {
            let author = read_named(entry, "author").unwrap_or_default();
            let at = read_named(entry, "at").unwrap_or_default();
            if !author.is_empty() && !at.is_empty() && keys.insert(message_key(entry)) {
                let mut one = Members::default();
                set_text(&mut one, "author", author);
                set_text(&mut one, "at", at);
                found.push(Value::Dict(one));
            }
        }
    }
    (found, keys)
}

/// The key of the first message of `note` that `removed` does not name, None for
/// a note with none.
fn find_first(note: &Value, removed: &HashSet<Mark>) -> Option<Mark> {
    let mut first = None;
    for message in list_of(note, "messages") {
        if matches!(message, Value::Dict(_)) {
            let (time, key) = (read_time(message), message_key(message));
            if !removed.contains(&key) && first.as_ref().is_none_or(|(held, _)| time < *held) {
                first = Some((time, key));
            }
        }
    }
    first.map(|(_, key)| key)
}

/// `find_first` of a note of the file and of one of a page, without the messages
/// that either says are removed.
fn find_firsts(have: &Value, note: &Value) -> [Option<Mark>; 2] {
    let (_, removed) = read_removed([have, note]);
    [find_first(have, &removed), find_first(note, &removed)]
}

/// Whether two notes have the same first message.
fn share_words(have: &Value, note: &Value) -> bool {
    let [one, other] = find_firsts(have, note);
    one.is_some() && one == other
}

/// Whether two anchors are equal but for the members `but`.
fn is_same_anchor(one: &Members, other: &Members, but: &[&str]) -> bool {
    let holds = |one: &Members, other: &Members| {
        let mut compared = one.iter().filter(|(key, _)| !but.contains(&key.as_str()));
        compared.all(|(key, value)| other.get(key).is_some_and(|held| held.equals(value)))
    };
    holds(one, other) && holds(other, one)
}

/// What a page works out for the anchor of a note each time it saves it.
const WORKED_OUT: [&str; 2] = ["slide_id", "spot"];

/// Whether two values of the member `key` of a note are one to a person: an
/// anchor is, whatever the page worked out for it.
fn is_same_value(key: &str, one: &Value, other: &Value) -> bool {
    match (one, other) {
        (Value::Dict(one), Value::Dict(other)) if key == "anchor" => is_same_anchor(one, other, &WORKED_OUT),
        _ => one.equals(other),
    }
}

/// Whether a note of the file and one of a page under one id are one note: they
/// have the same first message or, when one has none, the same card and quote.
fn is_same_note(have: &Value, note: &Value) -> bool {
    let [one, other] = find_firsts(have, note);
    if one.is_some() && other.is_some() {
        return one == other;
    }
    ["card_id", "quote"].iter().all(|key| {
        let read = |note| {
            Value::get(note, "anchor").and_then(|anchor| anchor.get(key)).filter(|part| !matches!(part, Value::Null))
        };
        match (read(have), read(note)) {
            (Some(one), Some(other)) => one.equals(other),
            (one, other) => one.is_none() && other.is_none(),
        }
    })
}

/// Whether a note of the file has no message and marks what a note of a page
/// does. A deleted one is no mark of a note that is not deleted. The page works
/// the `spot` out at each save.
fn is_same_empty_mark(have: &Value, note: &Value) -> bool {
    let empty = Members::default();
    let read = |note| match Value::get(note, "anchor") {
        Some(Value::Dict(anchor)) => anchor,
        _ => &empty,
    };
    find_firsts(have, note)[0].is_none()
        && is_same_anchor(read(have), read(note), &["spot"])
        && (is_deleted(note) || !is_deleted(have))
}

fn is_deleted(note: &Value) -> bool {
    matches!(note.get("deleted"), Some(Value::Bool(true)))
}

/// Texts, each with a number.
type Places = HashMap<String, usize>;

/// Adds `text` to `places`; whether it was not there.
#[inline(never)]
fn add(places: &mut Places, text: &str, at: usize) -> bool {
    places.insert(text.to_string(), at).is_none()
}

#[inline(never)]
fn holds(places: &Places, text: &str) -> bool {
    places.contains_key(text)
}

/// The place of each note by its id, that of the last one with the id.
fn index(notes: &[Value]) -> Places {
    let mut places = Places::new();
    for (at, note) in notes.iter().enumerate() {
        if let Some(id) = id_of(note) {
            add(&mut places, id, at);
        }
    }
    places
}

/// How many page loads `page_ids` of a notes file holds, beside each other one
/// that made a note which holds no message.
const PAGES_KEPT: usize = 64;

/// The name of the page load that `message` comes from, "" when it gives none.
fn read_view(message: &Value) -> &str {
    read_named(message, "view").filter(|view| is_view(view)).unwrap_or_default()
}

/// What a message says of the page load that it comes from.
struct Origin<'a> {
    view: &'a str,
    /// The ids of the notes that the page was loaded with, None when it does not
    /// say.
    loaded: Option<Places>,
    /// The notes that the message names, as the page last sent them.
    copies: &'a [Value],
    /// The names of the members that the person changed on the page, by the page's
    /// id of the note. One that is not named is new to the file.
    changed: Option<&'a Value>,
}

impl<'a> Origin<'a> {
    fn read(message: &'a Value) -> Self {
        let view = read_view(message);
        let told = |key| message.get(key).filter(|_| !view.is_empty());
        let loaded = told("loaded").and_then(Value::as_list).map(|ids| {
            let mut loaded = Places::new();
            ids.iter().filter_map(Value::as_str).for_each(|id| _ = add(&mut loaded, id, 0));
            loaded
        });
        Self { view, loaded, copies: told("of").and_then(Value::as_list).unwrap_or_default(), changed: told("changed") }
    }
}

/// The file's id of each note that a page load knows by an id of its own, by that
/// id, as `page_ids` of the notes file holds them. Only this type changes
/// them there.
struct Names<'a> {
    origin: &'a Origin<'a>,
    ids: Members,
    /// The ids in the file of the notes that the other loads made, for a page that
    /// does not say what it was loaded with.
    made: Places,
}

impl<'a> Names<'a> {
    fn read(body: &Members, origin: &'a Origin<'a>) -> Self {
        let mut names = Self { origin, ids: Members::default(), made: Places::new() };
        if let Some(Value::Dict(pages)) = body.get("page_ids") {
            for (view, _) in pages.iter() {
                for (id, file_id) in page_ids(body.get("page_ids"), view) {
                    if *view == origin.view {
                        set_text(&mut names.ids, id, file_id);
                    } else if origin.loaded.is_none() && !view.is_empty() {
                        add(&mut names.made, file_id, 0);
                    }
                }
            }
        }
        names
    }

    /// Puts the ids in `body` when they changed. The load that they changed for
    /// is the last of those held. Of the ones before the last `PAGES_KEPT` those
    /// with a note that holds no message stay: nothing else tells whose it is.
    fn keep(self, body: &mut Members) {
        let ids = Value::Dict(self.ids);
        if Value::Dict(Self::read(body, self.origin).ids).equals(&ids) {
            return;
        }
        let mut pages = take_object(body, "page_ids");
        pages.remove(self.origin.view);
        set(&mut pages, self.origin.view, ids);
        let mut extra = pages.len().saturating_sub(PAGES_KEPT);
        if extra > 0 {
            let mut bare = Places::new();
            for note in body.get("notes").and_then(Value::as_list).unwrap_or_default() {
                if let (Some(id), false, None) = (id_of(note), is_deleted(note), find_firsts(note, note)[0]) {
                    add(&mut bare, id, 0);
                }
            }
            retain(&mut pages, &mut |_, ids| {
                let is_new = extra == 0;
                extra = extra.saturating_sub(1);
                let is_bare = |file_id: &Value| file_id.as_str().is_some_and(|file_id| holds(&bare, file_id));
                is_new || matches!(ids, Value::Dict(ids) if ids.iter().any(|(_, file_id)| is_bare(file_id)))
            });
        }
        set(body, "page_ids", Value::Dict(pages));
    }

    fn get(&self, id: &str) -> Option<&str> {
        self.ids.get(id).and_then(Value::as_str)
    }

    /// The id in the file of the page's note `id`.
    fn file_id<'b>(&'b self, id: &'b str) -> &'b str {
        self.get(id).unwrap_or(id)
    }

    fn is_loaded(&self, id: &str) -> bool {
        self.origin.loaded.as_ref().is_some_and(|loaded| holds(loaded, id))
    }

    /// Drops the id of each note of `sent` whose words are not those of the note
    /// that has it in the file: the pages that give no name share one map.
    fn drop_others(&mut self, notes: &[Value], sent: &[&Value]) {
        for note in sent {
            let id = id_of(note).unwrap_or_default();
            let have = self.get(id).and_then(|file_id| find_note(notes, file_id));
            if let Some([Some(one), Some(other)]) = have.map(|have| find_firsts(have, note))
                && one != other
            {
                self.ids.remove(id);
            }
        }
    }

    /// Finds the id in the file of each note of `sent` that has none here: its
    /// own, that of the note of the file which it is, or a new one. A page that
    /// says what it was loaded with is known by that: another note of it is in the
    /// file only under its first message, and each such note gets its id here.
    /// Else a note is told by its words and its place, one that another load made
    /// by its words alone, and only one stored under another id gets it here.
    fn claim(&mut self, notes: &[Value], sent: &[&Value]) {
        if self.origin.view.is_empty() {
            self.drop_others(notes, sent);
        }
        // Each note of the page once that has no id here, the last under its id.
        let mut unnamed: Vec<(&str, Vec<&Value>)> = Vec::new();
        let mut places = Places::new();
        let (mut used, mut taken) = (Places::new(), Places::new());
        for note in sent {
            let id = id_of(note).unwrap_or_default();
            add(&mut taken, id, 0);
            if self.get(id).is_none() {
                let at = places.get(id).copied().unwrap_or(unnamed.len());
                if at == unnamed.len() {
                    add(&mut places, id, at);
                    unnamed.push((id, Vec::new()));
                }
                unnamed[at].1.push(note);
            }
        }
        if unnamed.is_empty() {
            return;
        }
        for (_, file_id) in self.ids.iter() {
            let file_id = file_id.as_str().unwrap_or_default();
            add(&mut used, file_id, 0);
            add(&mut taken, file_id, 0);
        }
        // The notes of the file by their ids, in the order the ids first come. Of
        // notes with one id the last counts, the one that a merge changes.
        let held = index(notes);
        let mut listed = Places::new();
        let mut named: Vec<&Value> = Vec::new();
        for id in notes.iter().filter_map(id_of) {
            add(&mut taken, id, 0);
            if !id.is_empty() && add(&mut listed, id, 0) {
                named.push(&notes[held[id]]);
            }
        }
        let numbers = taken.keys().filter_map(|id| read_number(id.strip_prefix('n')?)?.1.parse::<u64>().ok());
        let mut number = numbers.max().unwrap_or(0);
        let is_told = self.origin.loaded.is_some();
        let mut own = vec![false; unnamed.len()];
        for (at, (id, copies)) in unnamed.iter().enumerate() {
            let have = held.get(*id).map(|&at| &notes[at]);
            own[at] = !holds(&used, id)
                && copies.iter().any(|note| {
                    have.is_none_or(|have| {
                        share_words(have, note)
                            || self.is_loaded(id)
                            // A note that is this one by its place alone gives way to one with its words.
                            || (!is_told
                                && !holds(&self.made, id)
                                && is_same_note(have, note)
                                && find_free(&named, &used, None, note, share_words).is_none())
                    })
                });
        }
        for (at, (id, _)) in unnamed.iter().enumerate() {
            if own[at] {
                add(&mut used, id, 0);
            }
        }
        for (at, (id, copies)) in unnamed.iter().enumerate() {
            if own[at] {
                if is_told && !self.is_loaded(id) {
                    set_text(&mut self.ids, id, id);
                }
                continue;
            }
            let note = copies[0];
            let by_words = find_free(&named, &used, None, note, share_words);
            let by_mark = || find_free(&named, &used, Some(&self.made), note, is_same_empty_mark);
            if let Some(file_id) = by_words.or_else(|| if is_told { None } else { by_mark() }) {
                add(&mut used, file_id, 0);
                set_text(&mut self.ids, id, file_id);
                continue;
            }
            loop {
                // Past the last number the free ones come.
                number = number.wrapping_add(1);
                let file_id = format!("n{number}");
                if add(&mut taken, &file_id, 0) {
                    set_text(&mut self.ids, id, &file_id);
                    break;
                }
            }
        }
    }
}

/// The id of the first of `named`, notes of the file, that is `note` by `is_one`
/// and whose id is neither `used` nor among those that other loads `made`.
fn find_free<'a>(
    named: &[&'a Value],
    used: &Places,
    made: Option<&Places>,
    note: &Value,
    is_one: fn(&Value, &Value) -> bool,
) -> Option<&'a str> {
    named.iter().find_map(|have| {
        let id = id_of(have)?;
        (!holds(used, id) && !made.is_some_and(|made| holds(made, id)) && is_one(have, note)).then_some(id)
    })
}

/// The first of `notes` with the id `id`.
fn find_note<'a>(notes: &'a [Value], id: &str) -> Option<&'a Value> {
    notes.iter().find(|note| id_of(note) == Some(id))
}

/// The id in the file of the note that a message calls `id`. A note that the page
/// made and that no save stored comes along with the message: it is claimed as a
/// save claims it, and added to `body` when no note there is it.
fn name_note(body: &mut Members, origin: &Origin<'_>, id: &str) -> String {
    let mut names = Names::read(body, origin);
    let is_known = names.get(id).is_some() || names.is_loaded(id);
    let Some(mine) = origin.copies.iter().find(|note| !is_known && id_of(note) == Some(id)) else {
        return names.file_id(id).to_string();
    };
    let mut notes = take_list(body, "notes");
    names.claim(&notes, &[mine]);
    let file_id = names.file_id(id).to_string();
    if find_note(&notes, &file_id).is_none() {
        let mut note = copy(mine);
        if let Value::Dict(members) = &mut note {
            set_text(members, "id", &file_id);
        }
        notes.push(note);
    }
    set(body, "notes", Value::List(notes));
    names.keep(body);
    file_id
}

/// Puts what the person changed in `note` on a page into `have`, the note of the
/// file: of the members that `changed` names, of all without it, those that differ
/// from `base`, the page's copy of the note before. An anchor that marks the
/// place which the file has is taken too, for what the page worked out. The
/// messages of both stay, less those that either says are removed, and a deleted
/// note stays deleted.
fn merge_note(have: &mut Value, note: &Value, base: Option<&Value>, changed: Option<&[Value]>) {
    let (removed, keys) = read_removed([have, note]);
    let deleted = is_deleted(have) || is_deleted(note);
    let (Value::Dict(have), Value::Dict(members)) = (have, note) else {
        return;
    };
    let mut messages = take_list(have, "messages");
    merge_messages(&mut messages, list_of(note, "messages"), &keys);
    for (key, value) in members.iter() {
        let is_named = changed.is_none_or(|names| names.iter().any(|name| name.as_str() == Some(key)));
        let is_old = base.and_then(|base| base.get(key)).is_some_and(|base| is_same_value(key, base, value));
        let is_there = || key == "anchor" && have.get(key).is_some_and(|held| is_same_value(key, held, value));
        if (is_named && !is_old) || is_there() {
            // The messages are set below.
            set(have, key, if key == "messages" { Value::Null } else { copy(value) });
        }
    }
    set(have, "deleted", Value::Bool(deleted));
    set(have, "messages", Value::List(messages));
    if !removed.is_empty() {
        set(have, "removed", Value::List(removed));
    }
}

/// Merges the notes that a page sends into those of the file.
fn merge_notes(notes: &mut Vec<Value>, sent: &[&Value], page: &Page, names: &Names<'_>) {
    let mut places = index(notes);
    for note in sent {
        let id = id_of(note).unwrap_or_default();
        let file_id = names.file_id(id);
        let at = places.get(file_id).copied().unwrap_or(notes.len());
        if at < notes.len() {
            let base = page.base.get(id).and_then(|base| pyvalue::loads(base));
            let changed = names.origin.changed.and_then(|changed| changed.get(id)?.as_list());
            merge_note(&mut notes[at], note, base.as_ref(), changed);
        } else {
            add(&mut places, file_id, at);
            notes.push(copy(note));
        }
        if let (Value::Dict(members), true) = (&mut notes[at], file_id != id) {
            set_text(members, "id", file_id);
        }
    }
}

/// Saves those of the notes `sent` by a page that have an id, and takes them as
/// the page's last copies.
#[inline(never)]
fn save_notes(document: &Document<'_>, page: &mut Page, origin: &Origin<'_>, sent: &[Value]) -> Result<(), Fault> {
    let sent: Vec<&Value> = sent.iter().filter(|note| id_of(note).is_some_and(|id| !id.is_empty())).collect();
    change_notes(document, &mut |body| {
        let mut names = Names::read(body, origin);
        let mut notes = take_list(body, "notes");
        names.claim(&notes, &sent);
        merge_notes(&mut notes, &sent, page, &names);
        set(body, "notes", Value::List(notes));
        names.keep(body);
        Ok(())
    })?;
    sent.into_iter().for_each(|note| page.keep(std::slice::from_ref(note)));
    Ok(())
}

/// Removes the members that `is_kept` does not name.
fn retain(members: &mut Members, is_kept: &mut dyn FnMut(&str, &Value) -> bool) {
    for (key, value) in members.take() {
        if is_kept(&key, &value) {
            members.insert(key, value);
        }
    }
}

/// Stores in `body` the words that the page load `view` has typed on the note
/// `id` and not sent, beside those of the other notes. An empty text clears them;
/// with `clears`, a list of texts, only words that are among them or that `view`
/// wrote.
fn put_draft(body: &mut Members, id: &str, text: &str, view: &str, clears: Option<&[Value]>) {
    let mut drafts = take_object(body, "drafts");
    retain(&mut drafts, &mut |_, value| value.as_str().is_some_and(|text| !text.is_empty()));
    let last = |key: &str| body.get(key).and_then(Value::as_str);
    if let (Some(note), Some(text)) = (last("draft_note"), last("draft"))
        && !text.is_empty()
        && drafts.get(note).is_none()
    {
        set_text(&mut drafts, note, text);
    }
    let mut writers = take_object(body, "drafts_by");
    retain(&mut writers, &mut |note, writer| drafts.get(note).is_some() && writer.as_str().is_some());
    let is_kept = text.is_empty()
        && writers.get(id).and_then(Value::as_str) != Some(view)
        && drafts
            .get(id)
            .and_then(Value::as_str)
            .is_some_and(|held| clears.is_some_and(|clears| clears.iter().all(|text| text.as_str() != Some(held))));
    if !is_kept {
        writers.remove(id);
        if text.is_empty() {
            drafts.remove(id);
        } else {
            set_text(&mut drafts, id, text);
            if !view.is_empty() {
                set_text(&mut writers, id, view);
            }
        }
    }
    set(body, "drafts", Value::Dict(drafts));
    body.remove("drafts_by");
    if !writers.is_empty() {
        set(body, "drafts_by", Value::Dict(writers));
    }
    if !text.is_empty() {
        set_text(body, "draft", text);
        set_text(body, "draft_note", id);
    } else if !is_kept && body.get("draft_note").is_none_or(|note| !is_true(note) || note.as_str() == Some(id)) {
        set_text(body, "draft", "");
        body.remove("draft_note");
    }
}

// -- the answers and widgets of a page ----------------------------------------

/// The answer that a message gives, held against `fields`, the answers of the
/// page with their choices, as the notes file keeps it.
fn check_answer(
    id: Option<&Value>,
    choice: Option<&Value>,
    text: Option<&Value>,
    fields: Option<&Value>,
) -> Result<Members, Fault> {
    let Some(id) = id.and_then(Value::as_str).filter(|id| !strip(id).is_empty()) else {
        return refuse(400, "an answer names its id");
    };
    let Some(text) = text.and_then(Value::as_str) else {
        return refuse(400, "an answer's text is a string");
    };
    let one_word = "an answer's choice is one word or null";
    let choice = match choice {
        None | Some(Value::Null) => "",
        Some(Value::Str(choice)) => choice,
        Some(_) => return refuse(400, one_word),
    };
    let Some(field) = fields.and_then(|fields| fields.get(id)) else {
        return refuse(400, "the page holds no answer with that id");
    };
    let offers = |field: &Value| {
        let choices = field.get("choices").and_then(Value::as_list).unwrap_or_default();
        choices.iter().any(|offered| offered.as_str() == Some(choice))
    };
    let is_offered = matches!(fields, Some(Value::Dict(fields)) if fields.iter().any(|(_, field)| offers(field)));
    if !choice.is_empty() && !is_offered {
        return refuse(400, "the page does not offer that choice");
    }
    let choice = strip(choice);
    if join_words(choice).contains(' ') {
        return refuse(409, one_word);
    }
    let mut given = Members::default();
    set(&mut given, "choice", if choice.is_empty() { Value::Null } else { as_text(choice) });
    set_text(&mut given, "text", text);
    set_text(&mut given, "about", read_named(field, "about").unwrap_or_default());
    set(&mut given, "at", Value::Str(format_now()));
    Ok(given)
}

/// Puts `value` under `id` in the object that the member `key` of `body` is.
fn put_in(body: &mut Members, key: &str, id: &str, value: Members) {
    let mut held = take_object(body, key);
    set(&mut held, id, Value::Dict(value));
    set(body, key, Value::Dict(held));
}

/// Stores the record of a widget, and what it picked as the answer of the page's
/// question of the same id.
#[inline(never)]
fn save_widget(document: &Document<'_>, record: &Value, fields: Option<&Value>) -> Result<(), Fault> {
    let part = |key| read_named(record, key).filter(|part| !strip(part).is_empty());
    let (Some(kind), Some(id)) = (part("type"), part("id")) else {
        return refuse(400, "a widget message holds a record with a type and an id");
    };
    let (kind, id) = (kind.to_string(), id.to_string());
    let picked = record.get("choice").or_else(|| record.get("picked"));
    let mut given = None;
    if picked.is_some() && record.get("text").is_some() && fields.is_some_and(|fields| fields.get(&id).is_some()) {
        let choice = picked.filter(|picked| picked.as_str() != Some("-"));
        given = Some(check_answer(record.get("id"), choice, record.get("text"), fields)?);
    }
    let refused_status = if given.is_some() { 409 } else { 400 };
    // An answer is stored even when the rest of the record cannot be.
    let unstorable = write_json(record).err();
    if let (Some(fault), None) = (&unstorable, &given) {
        return refuse(400, &fault.words);
    }
    let mut key = String::from("[");
    write_string(&mut key, &kind);
    key.push(',');
    write_string(&mut key, &id);
    key.push(']');
    // A file can also hold the record under its type and id with a colon between.
    let old = format!("{kind}:{id}");
    let mut held = Members::default();
    set(&mut held, "record", copy(record));
    set(&mut held, "at", Value::Str(format_now()));

    let saved = change_notes(document, &mut |body| {
        if let Some(given) = given.take() {
            put_in(body, "answers", &id, given);
        }
        if unstorable.is_some() {
            return Ok(());
        }
        if let Some(Value::Dict(widgets)) = body.get_mut("widgets") {
            let is_part = |held: &Value, key, part: &str| read_named(held, key) == Some(part);
            let is_same = |held: &Value| is_part(held, "type", &kind) && is_part(held, "id", &id);
            if widgets.get(&old).and_then(|held| held.get("record")).is_some_and(is_same) {
                widgets.remove(&old);
            }
        }
        put_in(body, "widgets", &key, mem::take(&mut held));
        Ok(())
    });
    saved.map_err(|fault| refusal(if fault.status == 409 { refused_status } else { fault.status }, &fault.words))?;
    unstorable.map_or(Ok(()), |fault| refuse(400, &fault.words))
}

// -- a send, a tour and a move ------------------------------------------------

/// `text` in the quotes that Python's `repr` gives it, its control characters and
/// lone surrogates escaped.
fn quote(text: &str) -> String {
    let mark = if text.contains('\'') && !text.contains('"') { '"' } else { '\'' };
    let mut out = String::from(mark);
    for code in codes(text) {
        match char::from_u32(code) {
            Some('\n') => out.push_str("\\n"),
            Some('\r') => out.push_str("\\r"),
            Some('\t') => out.push_str("\\t"),
            Some(c) if c == '\\' || c == mark => out.extend(['\\', c]),
            Some(c) if c.is_control() => out.push_str(&format!("\\x{code:02x}")),
            Some(c) => out.push(c),
            None => out.push_str(&format!("\\u{code:04x}")),
        }
    }
    out.push(mark);
    out
}

/// The digits of the number after the one that `digits`, with no leading zero,
/// write.
fn follow(digits: &str) -> String {
    let rest = digits.trim_end_matches('9');
    let zeros = "0".repeat(digits.len() - rest.len());
    match rest.as_bytes().last() {
        None => format!("1{zeros}"),
        Some(last) => format!("{}{}{zeros}", &rest[..rest.len() - 1], char::from(last + 1)),
    }
}

/// Writes `body` as the file that follows those of `reader` named
/// `<prefix><n>.json`, with its number as the member `key`.
fn write_next(reader: &Reader<'_>, prefix: &str, body: &mut Members, key: &str) -> Result<(), Fault> {
    let mut number = reader.listing.numbered(prefix).pop().map_or_else(String::new, |((_, digits), _)| digits);
    loop {
        number = follow(&number);
        set(body, key, Value::Int(number.as_str().into()));
        let text = write_members(body)?;
        match write_new(&reader.review.join(format!("{prefix}{number}.json")), &text) {
            Err(fault) if fault.is_taken => {}
            done => return done,
        }
    }
}

/// Whether the note `have` of the file is there and holds each message of `note`,
/// the page's copy of it when there is one, or says that it is removed.
fn holds_words(have: Option<&Value>, note: Option<&Value>) -> bool {
    let (Some(have), Some(note)) = (have, note) else {
        return have.is_some();
    };
    let (_, mut held) = read_removed([have, &Value::Null]);
    held.extend(list_of(have, "messages").iter().filter(|message| matches!(message, Value::Dict(_))).map(message_key));
    let mut messages = list_of(note, "messages").iter();
    messages.all(|message| !matches!(message, Value::Dict(_)) || held.contains(&message_key(message)))
}

/// Writes the next send of the review, once the notes file holds each note that
/// the page calls by one of `ids`, with its words. A note made on a page that says
/// what it was loaded with has its id in the file's `page_ids` once it is saved.
/// `at` is the time of the send when it is one.
#[inline(never)]
fn write_send(
    document: &Document<'_>,
    reader: &Reader<'_>,
    ids: &[&str],
    origin: &Origin<'_>,
    at: Option<&Value>,
) -> Result<(), Fault> {
    let path = document.notes_path();
    let _turn = take_turn(&path)?;
    let held = match read_notes(&path)? {
        Some(Value::Dict(ref mut held)) => mem::take(held),
        _ => Members::default(),
    };
    let names = Names::read(&held, origin);
    let notes = held.get("notes").and_then(Value::as_list).unwrap_or_default();
    let is_saved = |id: &str| {
        let have = find_note(notes, names.file_id(id));
        // The last copy of a note counts.
        let copy = origin.copies.iter().rev().find(|note| id_of(note) == Some(id));
        (origin.loaded.is_none() || names.get(id).is_some() || names.is_loaded(id)) && holds_words(have, copy)
    };
    let unsaved: Vec<String> = ids.iter().filter(|id| !is_saved(id)).map(|id| quote(id)).collect();
    if !unsaved.is_empty() {
        return Err(Fault::refused(format!("not sent, the notes file does not hold {}", unsaved.join(", "))));
    }
    let prefix = format!("{}.send", document.id);
    let _sends = take_turn(&document.review.join(&prefix))?;
    let at = at.filter(|at| read_moment(Some(at)).is_some()).and_then(Value::as_str);
    let mut body = make_members(r#"{"id": null, "n": null}"#);
    document.mark(&mut body);
    set(&mut body, "at", at.map_or_else(|| Value::Str(format_now()), as_text));
    write_next(reader, &format!("{prefix}."), &mut body, "n")
}

/// Keeps in `body` the highest round of the tour that the page has shown, and
/// the hash of the page file it was shown on.
fn mark_tour(body: &mut Members, round: &str, page: Option<&str>) {
    let read = |digits: &str| digits.parse::<i64>().unwrap_or(i64::MAX);
    if let Some(Value::Int(seen)) = body.get("tour_seen")
        && read(seen) > read(round)
    {
        return;
    }
    set(body, "tour_seen", Value::Int(round.into()));
    match page {
        Some(page) => set_text(body, "tour_seen_page", page),
        None => _ = body.remove("tour_seen_page"),
    }
}

/// Anchors the note `id` to the card `card`, and drops a proposal for that card.
fn accept_move(body: &mut Members, origin: &Origin<'_>, id: &str, card: &str) -> Result<(), Fault> {
    let file_id = name_note(body, origin, id);
    let Some(Value::List(notes)) = body.get_mut("notes") else {
        return Ok(());
    };
    let Some(Value::Dict(note)) = notes.iter_mut().find(|note| id_of(note) == Some(&file_id)) else {
        return Err(Fault::refused(format!("no note {} in the notes of this review", quote(id))));
    };
    let mut anchor = take_object(note, "anchor");
    set_text(&mut anchor, "card_id", card);
    set(note, "anchor", Value::Dict(anchor));
    if note.get("proposal").and_then(|proposal| read_named(proposal, "card_id")) == Some(card) {
        note.remove("proposal");
    }
    Ok(())
}

// -- the messages of a page ---------------------------------------------------

/// `POST /r/<id>/<i>/<token>/message`.
fn take_message(call: &mut Call<'_>) -> Result<String, Fault> {
    let files = &mut call.ground.memory.files;
    let id = &call.address.id;
    let (name, request) = find_open(files, id)?;
    let Some(position) = read_digits(call.address.position.as_bytes()) else {
        return refuse(400, "the document index is a number");
    };
    if position >= request.files.len() || !request.is_page(position) {
        return refuse(404, "the review has no such page");
    }
    refuse_reading(&request)?;
    let message = read_body(mem::take(&mut call.request.body))?;
    let kind = read_named(&message, "type").unwrap_or_default();
    call.ground.wakes = true;
    answer_review(files, &name, false, &mut |reader| {
        let session = call.ground.project.sessions.get(id, position, read_view(&message));
        let Some(mut page) = hold_within(&session, LOCK_TIME) else {
            return refuse(503, "another message of the page is being saved");
        };
        if matches!(kind, "answer" | "widget") && page.fields.is_none() {
            let path = reader.locate(&request, position);
            fault::tick();
            let text = path.and_then(|path| fs::read(path).ok());
            fault::pause();
            page.fields = text.map(|text| Arc::new(page_fields(&String::from_utf8_lossy(&text))));
        }
        let document = Document { review: reader.review, id, position, file: &request.files[position] };
        let rev = save_message(&document, reader, &mut page, kind, &message)?;
        Ok(format!("{{\"type\": \"saved\", \"rev\": {}}}", rev.as_deref().unwrap_or("null")))
    })
}

/// Refuses a save older than the last one of the session, `last`.
fn refuse_older(rev: Option<u64>, last: Option<u64>, words: &str) -> Result<(), Fault> {
    if rev.zip(last).is_some_and(|(rev, last)| rev < last) { refuse(409, words) } else { Ok(()) }
}

/// Checks one message of a page and stores it, and leaves the message whole; the
/// digits of the revision it carries.
fn save_message(
    document: &Document<'_>,
    reader: &Reader<'_>,
    page: &mut Page,
    kind: &str,
    message: &Value,
) -> Result<Option<String>, Fault> {
    let has_rev = matches!(kind, "notes" | "draft" | "answer" | "widget");
    let digits = match message.get("rev").filter(|_| has_rev) {
        None | Some(Value::Null) => None,
        Some(Value::Int(digits)) if !digits.starts_with('-') => Some(digits.to_string()),
        Some(_) => return refuse(400, "a rev is a whole number"),
    };
    let rev = digits.as_ref().map(|digits| digits.parse().unwrap_or(u64::MAX));
    match kind {
        "notes" => {
            let Some(sent) = message.get("notes").and_then(Value::as_list) else {
                return refuse(400, "notes is a list");
            };
            refuse_older(rev, page.notes_rev, "a newer save of the notes is already written")?;
            save_notes(document, page, &Origin::read(message), sent)?;
            page.notes_rev = page.notes_rev.max(rev);
        }
        "draft" => {
            let (Some(note), Some(text)) = (read_named(message, "note"), read_named(message, "text")) else {
                return refuse(400, "a draft is a note id and a text");
            };
            let of_note = page.draft_revs.iter().position(|(held, _)| held == note);
            let last = of_note.map(|at| page.draft_revs[at].1);
            refuse_older(rev, last, "a newer draft is already written")?;
            let origin = Origin::read(message);
            let clears = message.get("clears").and_then(Value::as_list).filter(|_| !origin.view.is_empty());
            change_notes(document, &mut |body| {
                let note = name_note(body, &origin, note);
                put_draft(body, &note, text, origin.view, clears);
                Ok(())
            })?;
            match (of_note, rev) {
                (Some(at), Some(rev)) => page.draft_revs[at].1 = rev,
                (None, Some(rev)) => page.draft_revs.push((note.to_string(), rev)),
                _ => {}
            }
        }
        "answer" => {
            let part = |key| message.get(key);
            let mut given = check_answer(part("id"), part("choice"), part("text"), page.fields.as_deref())?;
            let id = read_named(message, "id").unwrap_or_default();
            change_notes(document, &mut |body| {
                put_in(body, "answers", id, mem::take(&mut given));
                Ok(())
            })?;
        }
        "widget" => save_widget(document, message.get("record").unwrap_or(&Value::Null), page.fields.as_deref())?,
        "send" => {
            let names = message.get("notes").and_then(Value::as_list);
            let names: Option<Vec<&str>> = names.and_then(|names| names.iter().map(Value::as_str).collect());
            let Some(names) = names else {
                return refuse(400, "a send names a list of note ids");
            };
            if !matches!(message.get("at"), None | Some(Value::Null | Value::Str(_))) {
                return refuse(400, "a send's time is text");
            }
            write_send(document, reader, &names, &Origin::read(message), message.get("at"))?;
        }
        "tour" => {
            let round = match message.get("round") {
                Some(Value::Int(digits)) if !digits.starts_with('-') && &**digits != "0" => Some(digits),
                _ => None,
            };
            let (Some(Value::Bool(true)), Some(round)) = (message.get("seen"), round) else {
                return refuse(400, "a tour mark is seen and a round from 1");
            };
            let is_hash =
                |page: &&str| page.len() == 64 && page.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'));
            let page = read_named(message, "page").filter(is_hash);
            change_notes(document, &mut |body| {
                mark_tour(body, round, page);
                Ok(())
            })?;
        }
        "move-accepted" => {
            let part = |key| read_named(message, key).filter(|part| !part.is_empty());
            let (Some(note), Some(card)) = (part("note"), part("card_id")) else {
                return refuse(400, "a move names a note and a card");
            };
            let origin = Origin::read(message);
            change_notes(document, &mut |body| accept_move(body, &origin, note, card))?;
        }
        _ => return refuse(400, "an unknown message"),
    }
    Ok(digits)
}

// -- the answers of the bar ---------------------------------------------------

/// Refuses when a page among `positions` holds a question with no answer; none
/// does in a review whose documents have no place.
fn refuse_open_questions(
    reader: &mut Reader<'_>,
    name: &str,
    request: &Request,
    assets: &Assets,
    positions: &[usize],
) -> Result<(), Fault> {
    if !reader.is_located(request) {
        return Ok(());
    }
    let count: usize = positions.iter().map(|&at| reader.find_open_answers(name, request, at).len()).sum();
    if count == 0 {
        return Ok(());
    }
    let words = assets.open().and_then(|folder| folder.read("words.json"));
    let words = words.ok().and_then(|words| pyvalue::loads(std::str::from_utf8(&words).ok()?));
    let words = words.and_then(|words| word_open_questions(count, &words));
    refuse(409, &words.unwrap_or_else(|| format!("open questions: {count}")))
}

/// What the human answers a review with.
struct Reply<'a> {
    word: Verdict,
    note: &'a str,
    /// The positions with no answer yet, and those that hold the other word.
    fresh: Vec<usize>,
    changed: Vec<usize>,
    /// Whether the review holds no answer at all.
    is_first: bool,
}

impl Reply<'_> {
    /// The answer to the documents at `positions` as its file holds it: a whole
    /// answer, or one that says where each of its documents is listed.
    fn build(&self, request: &Request, positions: &[usize], is_whole: bool) -> Members {
        let word = || as_text(self.word.as_str());
        let (note, is_alone) = (strip(self.note), request.files.len() == 1);
        let mut body =
            make_members(r#"{"id": null, "file": null, "verdict": null, "notes": null, "comments": [], "edited": []}"#);
        set_text(&mut body, "id", request.id.as_ref().and_then(Value::as_str).unwrap_or_default());
        set_text(&mut body, "file", &request.files[positions[0]]);
        set(&mut body, "verdict", word());
        let mut lines = String::new();
        if is_whole && is_alone {
            lines.push_str(self.note);
        } else {
            let mut entries = Vec::new();
            for &position in positions {
                let file = &request.files[position];
                let mut entry = make_members(r#"{"file": null, "read": true}"#);
                set_text(&mut entry, "file", file);
                set(&mut entry, "verdict", word());
                if !is_whole {
                    set(&mut entry, "index", as_number(position as u64));
                }
                if !note.is_empty() {
                    set_text(&mut entry, "note", note);
                    if !lines.is_empty() {
                        lines.push('\n');
                    }
                    if !is_alone {
                        lines.push_str(file.rsplit('/').next().unwrap_or_default());
                        lines.push_str(": ");
                    }
                    lines.push_str(note);
                }
                entries.push(Value::Dict(entry));
            }
            set(&mut body, "files", Value::List(entries));
        }
        set(&mut body, "notes", Value::Str(lines));
        set(&mut body, "at", Value::Str(format_now()));
        body
    }

    /// Writes one answer for the documents with none, and a revision for each
    /// that holds the other word; the positions written, as a JSON list. A fault
    /// that `is_taken` when the answer file is there already.
    fn write(mut self, reader: &Reader<'_>, name: &str, request: &Request) -> Result<String, Fault> {
        refuse_unread(reader)?;
        if let Some(first) = self.fresh.first() {
            let is_whole = self.is_first && self.fresh.len() == request.files.len();
            let end = if is_whole { ".verdict.json".to_string() } else { format!(".verdict.{first}.json") };
            let text = write_members(&mut self.build(request, &self.fresh, is_whole))?;
            write_new(&reader.review.join(beside(name, &end)), &text)?;
        }
        for &position in &self.changed {
            let prefix = beside(name, &format!(".revision.{position}."));
            write_next(reader, &prefix, &mut self.build(request, &[position], false), "revision")?;
        }
        self.fresh.append(&mut self.changed);
        order::sort(&mut self.fresh);
        Ok(format!("{:?}", self.fresh))
    }
}

/// The answer to a fault of `Reply::write`; `status` and `words` when the review
/// was answered meanwhile.
#[cold]
fn refuse_reply<T>(fault: Fault, status: u16, words: &str) -> Result<T, Fault> {
    match fault.status {
        _ if fault.is_taken => refuse(status, words),
        409 => refuse(400, &fault.words),
        other => refuse(other, &fault.words),
    }
}

/// `POST /r/<id>/<token>/verdict`: the human's answer to one document, and to
/// the page or record paired with it.
fn take_verdict(call: &mut Call<'_>) -> Result<String, Fault> {
    let (name, request, body) = open_answered(call)?;
    let body = read_object(body, &["document", "note", "verdict"], false)?;
    let position = read_position(&body, &request)?;
    let word = match read_named(&body, "verdict") {
        Some("approved") => Verdict::Approved,
        Some("changes") => Verdict::Changes,
        _ => return refuse(400, "the verdict is approved or changes"),
    };
    let note = match body.get("note") {
        None | Some(Value::Null) => "",
        Some(Value::Str(note)) => note,
        Some(_) => return refuse(400, "the note is text"),
    };
    if word == Verdict::Changes && strip(note).is_empty() {
        return refuse(400, "a request for changes carries a note");
    }
    call.ground.wakes = true;
    answer_review(&mut call.ground.memory.files, &name, true, &mut |reader| {
        let wanted = request.unit_positions(position);
        if word == Verdict::Approved {
            refuse_open_questions(reader, &name, &request, &call.ground.project.assets, &wanted)?;
        }
        let moved = reader.moved(&name, &request);
        if wanted.iter().any(|&at| moved[at]) {
            return refuse(409, "a newer review holds this document");
        }
        let held = reader.read_answers(&name, &request).verdicts;
        let (mut fresh, mut changed) = (wanted.clone(), wanted);
        fresh.retain(|&at| held[at].is_none());
        changed.retain(|&at| held[at].is_some_and(|held| held != word));
        if fresh.is_empty() && changed.is_empty() {
            return refuse(409, &format!("the document already holds the verdict {}", word.as_str()));
        }
        if reader.listed_later(&name, &request, &changed) {
            return refuse(409, "a newer review lists this document");
        }
        let is_first = held.iter().all(Option::is_none);
        match (Reply { word, note, fresh, changed, is_first }).write(reader, &name, &request) {
            Err(fault) => refuse_reply(fault, 409, "the document was answered while this answer was written"),
            Ok(written) => {
                Ok(format!("{{\"type\": \"answered\", \"verdict\": \"{}\", \"documents\": {written}}}", word.as_str()))
            }
        }
    })
}

/// `POST /r/<id>/<token>/done`: approves what is not approved and closes the
/// review. A document that a newer review took over is left as it is.
fn take_done(call: &mut Call<'_>) -> Result<String, Fault> {
    let (name, request, body) = open_answered(call)?;
    read_object(body, &[], false)?;
    call.ground.wakes = true;
    answer_review(&mut call.ground.memory.files, &name, true, &mut |reader| {
        let held = reader.read_answers(&name, &request).verdicts;
        let mut open: Vec<usize> = (0..held.len()).filter(|&at| held[at] != Some(Verdict::Approved)).collect();
        let taken_over = reader.taken_over(&name, &request);
        let judged: Vec<usize> = open.iter().copied().filter(|&at| !taken_over[at]).collect();
        refuse_open_questions(reader, &name, &request, &call.ground.project.assets, &judged)?;
        if reader.compass_works(&name) {
            return refuse(409, "Compass is still answering a send");
        }
        // Each notes file is looked at, that of a Markdown document too: one that
        // cannot be read keeps the review open.
        reader.list_statuses(&name);
        let moved = reader.moved(&name, &request);
        let mut fresh = open.clone();
        fresh.retain(|&at| held[at].is_none() && !moved[at]);
        open.retain(|&at| held[at].is_some() && !reader.listed_later(&name, &request, &[at]));
        let is_first = held.iter().all(Option::is_none);
        let reply = Reply { word: Verdict::Approved, note: "", fresh, changed: open, is_first };
        match reply.write(reader, &name, &request) {
            Err(fault) => refuse_reply(fault, 410, "the review was answered while it was finished"),
            Ok(written) => {
                close(reader.review, &name)?;
                Ok(format!("{{\"type\": \"finished\", \"documents\": {written}}}"))
            }
        }
    })
}

/// Writes the mark of a review that is closed.
fn close(review: &Path, name: &str) -> Result<(), Fault> {
    fault::claim()?;
    fault::tick();
    Ok(fs::write(review.join(beside(name, ".closed")), b"")?)
}

/// `POST /r/<id>/<token>/close`: closes a page to read.
fn take_close(call: &mut Call<'_>) -> Result<String, Fault> {
    let files = &mut call.ground.memory.files;
    let (name, request) = find_open(files, &call.address.id)?;
    read_object(mem::take(&mut call.request.body), &[], false)?;
    if !request.read_only {
        return refuse(409, "only a page to read closes this way");
    }
    call.ground.wakes = true;
    close(files.review_folder(), &name)?;
    Ok("{\"type\": \"closed\"}".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(json: &str) -> Value {
        loads_strict(json).unwrap()
    }

    fn make_note(id: &str, second: u32) -> Value {
        read(&format!(
            r#"{{"id": "{id}", "anchor": {{"card_id": "c"}}, "messages": [{{"author": "human", "at": "2026-01-02T10:00:{second:02}+00:00", "text": "words {second}"}}]}}"#
        ))
    }

    /// The ids of a page that holds `ids`, was loaded with `loaded` and sends
    /// `sent`, once its notes are claimed among `held`.
    fn name_all(
        ids: &[(String, String)],
        loaded: Option<&[&str]>,
        held: &[Value],
        sent: &[Value],
    ) -> Vec<(String, String)> {
        let origin = Origin {
            view: if loaded.is_some() { "loadnumber1" } else { "" },
            loaded: loaded.map(|ids| ids.iter().map(|id| (id.to_string(), 0)).collect()),
            copies: &[],
            changed: None,
        };
        let mut names = Names { origin: &origin, ids: Members::default(), made: Places::new() };
        for (id, file_id) in ids {
            set_text(&mut names.ids, id, file_id);
        }
        names.claim(held, &sent.iter().collect::<Vec<_>>());
        names.ids.iter().map(|(id, file_id)| pair(id, file_id.as_str().unwrap())).collect()
    }

    fn list_added(held: &[Value], sent: &[Value]) -> Vec<(String, String)> {
        name_all(&[], None, held, sent)
    }

    fn pair(id: &str, file_id: &str) -> (String, String) {
        (id.to_string(), file_id.to_string())
    }

    #[test]
    fn a_time_is_written_in_utc_with_six_digits_after_the_second() {
        for (micros, wanted) in [
            (0, "1970-01-01T00:00:00.000000+00:00"),
            (951_782_399_999_999, "2000-02-28T23:59:59.999999+00:00"),
            (951_782_400_000_000, "2000-02-29T00:00:00.000000+00:00"),
            (951_868_800_000_000, "2000-03-01T00:00:00.000000+00:00"),
            (1_798_761_599_000_001, "2026-12-31T23:59:59.000001+00:00"),
            (4_107_542_400_000_000, "2100-03-01T00:00:00.000000+00:00"),
        ] {
            assert_eq!(format_time(micros), wanted);
        }
    }

    #[test]
    fn a_note_whose_id_another_holds_takes_a_new_one() {
        let held = [make_note("n1", 1), make_note("n4", 4)];
        assert_eq!(list_added(&held, &[make_note("n1", 7)]), [pair("n1", "n5")]);
        assert_eq!(list_added(&held, &[make_note("n1", 1)]), []);
    }

    #[test]
    fn a_note_that_the_file_holds_under_another_id_is_not_stored_twice() {
        let held = [make_note("n1", 1), make_note("n2", 2), make_note("n3", 3)];
        assert_eq!(list_added(&held, &[make_note("n1", 3)]), [pair("n1", "n3")]);
        // Two notes of the page are never one of the file.
        let sent = [make_note("n1", 3), make_note("n2", 3)];
        assert_eq!(list_added(&held, &sent), [pair("n1", "n3"), pair("n2", "n4")]);
        let sent = [make_note("n1", 3), make_note("n3", 3)];
        assert_eq!(list_added(&held, &sent), [pair("n1", "n4")]);
        // Nor does one keep an id that another is stored under.
        let ids = [pair("n9", "n3")];
        assert_eq!(name_all(&ids, None, &held, &[make_note("n3", 3)]), [pair("n9", "n3"), pair("n3", "n4")]);
    }

    #[test]
    fn a_page_that_says_what_it_was_loaded_with_is_known_by_that() {
        let mark = |id: &str| read(&format!(r#"{{"id": "{id}", "anchor": {{"card_id": "c"}}, "messages": []}}"#));
        // A mark at the place of another is a new note, and keeps the id it got.
        assert_eq!(name_all(&[], Some(&[]), &[mark("n1")], &[mark("n1")]), [pair("n1", "n2")]);
        assert_eq!(name_all(&[], Some(&[]), &[], &[mark("n1")]), [pair("n1", "n1")]);
        assert_eq!(
            name_all(&[pair("n1", "n2")], Some(&[]), &[mark("n1"), mark("n2")], &[mark("n1")]),
            [pair("n1", "n2")]
        );
        // One that it was loaded with is that note, whatever its words are.
        assert_eq!(name_all(&[], Some(&["n1"]), &[make_note("n1", 1)], &[make_note("n1", 2)]), []);
        assert_eq!(
            name_all(&[], Some(&[]), &[make_note("n1", 9), make_note("n4", 1)], &[make_note("n1", 1)]),
            [pair("n1", "n4")]
        );
    }

    #[test]
    fn an_id_that_pages_with_no_name_share_counts_while_the_words_agree() {
        let held = [make_note("n1", 1), make_note("n2", 2)];
        let ids = [pair("n1", "n2")];
        assert_eq!(name_all(&ids, None, &held, &[make_note("n1", 2)]), ids);
        assert_eq!(name_all(&ids, None, &held, &[make_note("n1", 1)]), []);
        assert_eq!(name_all(&ids, None, &held, &[make_note("n1", 3)]), [pair("n1", "n3")]);
        assert_eq!(name_all(&ids, Some(&[]), &held, &[make_note("n1", 3)]), ids);
    }

    #[test]
    fn the_file_holds_the_ids_of_the_last_loads_that_changed() {
        let mut body = make_members(r#"{"page_ids": {"odd": 3, "loadnumber0": {"n1": "n7", "n2": 4}}}"#);
        let note = |body: &mut Members, view: &str, id: &str| {
            let origin = Origin { view, loaded: None, copies: &[], changed: None };
            let mut names = Names::read(body, &origin);
            set_text(&mut names.ids, id, "n9");
            names.keep(body);
        };
        let views = |body: &Members| match body.get("page_ids") {
            Some(Value::Dict(pages)) => pages.iter().map(|(view, _)| view.clone()).collect::<Vec<_>>(),
            _ => Vec::new(),
        };
        for number in 1..PAGES_KEPT {
            note(&mut body, &format!("loadnumber{number}"), "n1");
        }
        assert_eq!((views(&body).len(), views(&body)[0].as_str()), (PAGES_KEPT, "loadnumber0"), "the oldest went");
        note(&mut body, "loadnumber1", "n1");
        assert_eq!(views(&body)[1], "loadnumber1", "nothing changed");
        note(&mut body, "loadnumber0", "n3");
        assert_eq!(views(&body)[PAGES_KEPT - 1], "loadnumber0");
        let origin = Origin { view: "loadnumber0", loaded: None, copies: &[], changed: None };
        let names = Names::read(&body, &origin);
        assert_eq!((names.get("n1"), names.get("n2"), names.get("n3")), (Some("n7"), None, Some("n9")));
    }

    #[test]
    fn ids_that_come_out_as_the_file_has_them_leave_it_as_it_is() {
        let text = r#"{"page_ids": {"": {"n2": "n1", "n5": "n6"}, "loadnumber1": {"n1": "n2"}}}"#;
        let mut body = make_members(text);
        let origin = Origin { view: "", loaded: None, copies: &[], changed: None };
        let mut names = Names::read(&body, &origin);
        // The first note of an id tells that the words are others, the last one has them.
        names.claim(&[make_note("n1", 1), make_note("n1", 2), make_note("n2", 3)], &[&make_note("n2", 2)]);
        assert_eq!((names.get("n2"), names.get("n5")), (Some("n1"), Some("n6")));
        names.keep(&mut body);
        assert_eq!(dumps(&Value::Dict(body), Form::Line).as_deref(), Some(text));
    }

    #[test]
    fn a_number_of_any_length_is_followed() {
        let huge = "99999999999999999999999999";
        for (digits, wanted) in [
            ("", "1"),
            ("1", "2"),
            ("9", "10"),
            ("1099", "1100"),
            ("18446744073709551615", "18446744073709551616"),
            (huge, "100000000000000000000000000"),
        ] {
            assert_eq!(follow(digits), wanted);
        }
    }

    #[test]
    fn a_message_names_its_page_load_in_letters_and_digits() {
        for (view, wanted) in [
            (r#""0123456789abcdef""#, "0123456789abcdef"),
            (r#""1234567""#, ""),
            (r#""1234567-""#, ""),
            ("12345678", ""),
        ] {
            let message = read(&format!(r#"{{"view": {view}, "loaded": ["n1", 2], "of": [3]}}"#));
            let origin = Origin::read(&message);
            let is_named = !wanted.is_empty();
            assert_eq!(
                (origin.view, origin.loaded.is_some(), origin.copies.len()),
                (wanted, is_named, usize::from(is_named))
            );
        }
        let message = read(r#"{"view": "12345678", "loaded": {}, "of": "n1"}"#);
        assert!(Origin::read(&message).loaded.is_none() && Origin::read(&message).copies.is_empty());
    }

    #[test]
    fn a_note_never_goes_to_one_that_the_file_holds_under_an_id_in_use() {
        // A merge changes the last note of an id, so the first is not found.
        let held = [make_note("n1", 1), make_note("n2", 5), make_note("n2", 6)];
        assert_eq!(list_added(&held, &[make_note("n1", 5)]), [pair("n1", "n3")]);
        assert_eq!(list_added(&held, &[make_note("n1", 6)]), [pair("n1", "n2")]);
        let held = [make_note("n1", 1), make_note("n18446744073709551615", 2)];
        assert_eq!(list_added(&held, &[make_note("n1", 5)]), [pair("n1", "n0")]);
        let held = [make_note("n1", 1), make_note("n0", 3), make_note("n18446744073709551615", 2)];
        assert_eq!(list_added(&held, &[make_note("n1", 5)]), [pair("n1", "n2")]);
    }

    #[test]
    fn the_first_place_of_an_id_and_its_last_note_count() {
        let mark = |id: &str| read(&format!(r#"{{"id": "{id}", "anchor": {{"card_id": "d"}}, "messages": []}}"#));
        let held = [make_note("n1", 1), mark("n3"), mark("n2"), mark("n3")];
        assert_eq!(list_added(&held, &[mark("n1")]), [pair("n1", "n3")]);
    }

    #[test]
    fn a_held_value_that_is_no_message_hides_none() {
        let mut messages = vec![read(r#"["human", "T"]"#)];
        let sent = [read(r#"{"author": "human", "at": "T", "text": "x"}"#)];
        merge_messages(&mut messages, &sent, &HashSet::new());
        merge_messages(&mut messages, &sent, &HashSet::new());
        assert_eq!(messages.len(), 2);
        let mut messages = vec![read(r#"{"author": {"a": 1, "b": 2}, "at": "T"}"#)];
        merge_messages(&mut messages, &[read(r#"{"author": {"b": 2, "a": 1}, "at": "T"}"#)], &HashSet::new());
        assert_eq!(messages.len(), 1);
    }

    #[test]
    fn a_note_with_no_message_is_found_by_its_whole_anchor() {
        let mark = |id: &str, quote: &str, more: &str| {
            read(&format!(
                r#"{{"id": "{id}", "anchor": {{"card_id": "c", "quote": "{quote}"{more}}}, "messages": []}}"#
            ))
        };
        let deleted = |mut note: Value| {
            if let Value::Dict(members) = &mut note {
                set(members, "deleted", Value::Bool(true));
            }
            note
        };
        let held = [make_note("n1", 1), mark("n2", "a", r#", "spot": 1"#)];
        assert_eq!(list_added(&held, &[mark("n1", "a", r#", "spot": 2"#)]), [pair("n1", "n2")]);
        assert_eq!(list_added(&held, &[mark("n1", "a", r#", "part": 2"#)]), [pair("n1", "n3")]);
        let held = [make_note("n1", 1), deleted(mark("n2", "a", ""))];
        assert_eq!(list_added(&held, &[mark("n1", "a", "")]), [pair("n1", "n3")]);
        assert_eq!(list_added(&held, &[deleted(mark("n1", "a", ""))]), [pair("n1", "n2")]);
    }

    #[test]
    fn a_note_alike_by_its_place_gives_way_to_one_with_the_same_words() {
        let empty = read(r#"{"id": "n1", "anchor": {"card_id": "c"}, "messages": []}"#);
        assert_eq!(list_added(&[empty, make_note("n2", 5)], &[make_note("n1", 5)]), [pair("n1", "n2")]);
        let empty = read(r#"{"id": "n1", "anchor": {"card_id": "c"}, "messages": []}"#);
        assert_eq!(list_added(&[empty, make_note("n2", 6)], &[make_note("n1", 5)]), []);
    }

    #[test]
    fn a_merge_keeps_what_each_side_changed() {
        let base = read(r#"{"id": "n1", "resolved": false, "kind": "comment", "messages": []}"#);
        let note = read(
            r#"{"id": "n1", "resolved": false, "kind": "idea", "messages": [{"author": "human", "at": "2026-01-02T10:00:02Z"}]}"#,
        );
        let mut have = read(
            r#"{"id": "n1", "resolved": true, "kind": "comment", "deleted": true, "messages": [{"author": "compass", "at": "2026-01-02T10:00:03Z"}, {"text": "no time"}]}"#,
        );
        merge_note(&mut have, &note, Some(&base), None);
        assert_eq!(
            dumps(&have, Form::Line).unwrap(),
            r#"{"id": "n1", "resolved": true, "kind": "idea", "deleted": true, "messages": [{"text": "no time"}, {"author": "human", "at": "2026-01-02T10:00:02Z"}, {"author": "compass", "at": "2026-01-02T10:00:03Z"}]}"#
        );
    }

    #[test]
    fn a_message_that_either_side_removed_stays_removed() {
        let mut have = make_note("n1", 1);
        let note = read(
            r#"{"id": "n1", "messages": [], "removed": [{"author": "human", "at": "2026-01-02T10:00:01+00:00", "x": 1}]}"#,
        );
        merge_note(&mut have, &note, None, None);
        assert_eq!(have.get("messages").and_then(Value::as_list).map(<[Value]>::len), Some(0));
        let removed = dumps(have.get("removed").unwrap(), Form::Line).unwrap();
        assert_eq!(removed, r#"[{"author": "human", "at": "2026-01-02T10:00:01+00:00"}]"#);
    }

    #[test]
    fn brackets_inside_a_string_do_not_count_as_depth() {
        let lists = |count| format!("{}{}", "[".repeat(count), "]".repeat(count));
        assert!(!is_too_deep(&lists(MAX_DEPTH)));
        assert!(is_too_deep(&lists(MAX_DEPTH + 1)));
        assert!(!is_too_deep(&format!(r#"["\"{}", 1]"#, "[".repeat(2 * MAX_DEPTH))));
        assert!(!is_too_deep(&"[]".repeat(2 * MAX_DEPTH)));
    }

    #[test]
    fn a_name_is_quoted_as_repr_quotes_it() {
        for (text, wanted) in [("n1", "'n1'"), ("it's", "\"it's\""), ("'\"\\\n", r#"'\'"\\\n'"#), ("\u{7}", r"'\x07'")]
        {
            assert_eq!(quote(text), wanted);
        }
    }
}
