//! The page of a review, the files beside it, and the scripts and styles that a
//! bar loads: what `serve_page`, `serve_file` and `serve_asset` of
//! `reviewserve.py` answer, with the rules of `reviewfiles.py`.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read};
use std::ops::Range;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, UNIX_EPOCH};

use sha2::{Digest, Sha256};

use crate::assets::Folder;
use crate::project::FilePart;
use crate::proof::{hex, random, review_token};
use crate::pypath::plain;
use crate::pytext::is_word;
use crate::pyvalue::{self, Form, Members, Value, codes, dumps};
use crate::review::{match_start, page_fields};
use crate::routes::{Access, Address, Body, Call, Ground, Lane, Route, Run, Served, Shape};
use crate::server::{Answer, decode_query};
use crate::session::{Page, is_true, tour_plan};
use crate::waiting::{NoPage, Reader, Request, beside, holds_notes, is_space, strip, word_missing};
use crate::{fault, order, reload};

const fn get(shape: Shape, access: Access, run: Run) -> Route {
    Route { method: "GET", shape, access, lane: Lane::Page, body: Body::None, run }
}

pub const ROUTES: &[Route] = &[
    get(Shape::Page(""), Access::Token, send_page),
    get(Shape::PageFiles, Access::Token, send_file),
    get(Shape::Static, Access::Anyone, send_asset),
];

/// How often a notes file that is not whole is read, and the rest between.
const READ_TRIES: usize = 5;
const READ_REST: Duration = Duration::from_millis(20);
/// The scripts of a page and of a page to read, in their order.
const SCRIPTS: [&str; 3] = ["redirect.js", "page.js", "host.js"];
const READING_SCRIPTS: [&str; 3] = ["redirect.js", "reading.js", "read-only.js"];
/// What the note layer starts from on a page with no notes file, its members in
/// their order.
const STATE: &str = r#"{"saved": {"notes": [], "draft": "", "draft_note": null, "drafts": {}, "status": null,
"tour": [], "tour_plan": [], "answers": {}, "widgets": []}, "sends": 0, "seen_round": 0, "document": 0,
"answer": "idle", "answers": 0, "page": "", "channel": ""}"#;
const STATE_OPEN: &str = r#"<script type="application/json" id="compass-notes-state">"#;
const SCRIPT_OPEN: &str = "<script>";
const SCRIPT_CLOSE: &str = "</script>";
/// The elements whose content is no markup.
const RAW_ELEMENTS: [&str; 4] = ["<script", "<style", "<textarea", "<title"];
/// The files that a page's script or style reads across origins, as the origin
/// of a page is its own.
const CROSS_ORIGIN_READS: [&str; 2] = [".json", ".woff2"];
/// The record beside the review folder that holds the secret of the Python
/// service.
const SECRET_NAME: &str = "serve-python.json";

fn not_placed() -> Answer {
    Answer::refusal_with(404, "the review's documents cannot be placed")
}

fn not_found() -> Answer {
    Answer::refusal_with(404, "not found")
}

/// The key that the frame of the page at `position` in the bar and the page
/// served in it share.
pub fn channel_key(secret: &str, id: &str, position: usize) -> String {
    review_token(secret, &format!("channel\0{id}\0{position}"))
}

/// The refusal of what is asked of a review that was not found, for the reason
/// that `Reader::find` gives.
pub fn refuse_missing(why: Option<String>) -> Answer {
    let (status, words) = word_missing(why);
    Answer::refusal_with(status, &words)
}

/// The request file, the request and the position of the page that `address`
/// names, of a review that may be over.
fn find_page(reader: &mut Reader<'_>, address: &Address) -> Result<(String, Arc<Request>, usize), Answer> {
    let (name, request) = reader.find(&address.id).map_err(refuse_missing)?;
    let position = request.read_position(&address.position).map_err(|refused| match refused {
        NoPage::NotANumber => Answer::refusal_with(400, "the document index is a number"),
        _ => Answer::refusal_with(404, "the review has no such page"),
    })?;
    Ok((name, request, position))
}

// -- the page -----------------------------------------------------------------

/// What a request is told while the review folder cannot be listed.
pub const UNLISTED: &str = "the review folder cannot be read now";

/// The refusal of a page while the review folder cannot be listed.
pub fn refuse_unlisted(_: io::Error) -> Answer {
    Answer::refusal_with(503, UNLISTED)
}

/// `GET /r/<id>/<i>/<token>`: the page with what the note layer starts from and
/// the scripts that run it. A review that is not over gets a new session of the
/// page and the mark that it was seen.
fn send_page(call: &mut Call<'_>) -> Result<Served, Answer> {
    let Call { ground: Ground { project, memory, .. }, address, .. } = call;
    let files = &mut memory.files;
    files.forget(memory.changed.iter().map(String::as_str));
    let listing = files.list_folder().map_err(refuse_unlisted)?;
    let mut reader = files.read(&listing);
    let (name, request, position) = find_page(&mut reader, address)?;
    let path = reader.locate(&request, position).ok_or_else(not_placed)?;
    let unread = |_| Answer::refusal_with(404, "the page or the note layer cannot be read");
    fault::tick();
    let bytes = fs::read(path).map_err(unread)?;
    let text = String::from_utf8_lossy(&bytes);
    let folder = project.assets.open().map_err(unread)?;
    let words = read_words(&folder).map_err(unread)?;
    let sandbox = words.get("page_sandbox").and_then(Value::as_str).unwrap_or_default();
    let headers = format!(
        "Content-Security-Policy: sandbox {sandbox}; frame-ancestors 'self'\r\nX-Frame-Options: SAMEORIGIN\r\n"
    );
    let answer = |body| Answer { kind: "text/html; charset=utf-8", headers, body, ..Answer::refusal(200) };
    if request.read_only {
        return build_page(&text, &folder, None, READING_SCRIPTS)
            .map(|page| Served::Answer(answer(page)))
            .map_err(unread);
    }

    let review = reader.review.to_path_buf();
    let notes = Notes::read(&review.join(beside(&name, &format!(".notes.{position}.json"))));
    if notes.is_unread {
        return Ok(Served::Answer(reload::build(&project.assets, "unread", 1)));
    }
    // The wait for the notes is long enough for the other files to change.
    let listing = if notes.waited { files.list_folder().map_err(refuse_unlisted)? } else { listing };
    let mut reader = files.read(&listing).in_any_case().for_one();
    let has_ended = reader.has_ended(&name);
    // Each load has a session, and the pages that give no name share another.
    let sessions = if has_ended {
        None
    } else {
        let view = random::<8>().map(|bytes| hex(&bytes)).map_err(|_| Answer::refusal(500))?;
        let fields = Arc::new(page_fields(&text));
        let new =
            || Page { fields: Some(Arc::clone(&fields)), ..Page::new(notes.text.as_deref(), notes.body.as_ref()) };
        Some((new(), new(), view))
    };
    let view = sessions.as_ref().map(|(.., view)| view.as_str());
    let hash = hex(&Sha256::digest(&bytes));
    let channel = channel_key(&project.secret, &address.id, position);
    let body = notes.body.unwrap_or(Value::Null);
    let state = write_state(&mut reader, (&name, &request, position), body, hash, channel, view);
    let page = build_page(&text, &folder, Some(state), SCRIPTS).map_err(unread)?;
    if let Some((unnamed, named, view)) = sessions {
        project.sessions.begin(&address.id, position, "", unnamed);
        project.sessions.begin(&address.id, position, &view, named);
        let seen = beside(&name, ".seen");
        if !listing.has(&seen) {
            fault::tick();
            // One that another program made meanwhile stays as it is.
            let _ = OpenOptions::new().write(true).create_new(true).open(review.join(seen));
        }
    }
    Ok(Served::Answer(answer(page)))
}

/// The object of `words.json`.
fn read_words(folder: &Folder) -> io::Result<Value> {
    let text = folder.read("words.json")?;
    std::str::from_utf8(&text).ok().and_then(pyvalue::loads).ok_or_else(|| io::ErrorKind::InvalidData.into())
}

/// The notes file of a page.
struct Notes {
    /// None for a file that is not there or cannot be read.
    text: Option<String>,
    /// Its object, one that holds a list of notes.
    body: Option<Value>,
    /// Whether it was read more than once.
    waited: bool,
    /// Whether it is there and could not be read whole at any try.
    is_unread: bool,
}

impl Notes {
    /// Reads the file at `path`, and again while a program that writes it holds
    /// it or has left it half written.
    fn read(path: &Path) -> Self {
        let mut notes = Self { text: None, body: None, waited: false, is_unread: false };
        for attempt in 0..READ_TRIES {
            if attempt > 0 {
                fault::rest(READ_REST);
                notes.waited = true;
            }
            fault::tick();
            match fs::read_to_string(path) {
                Ok(text) => {
                    notes.body = pyvalue::loads(&text).filter(holds_notes);
                    notes.text = Some(text);
                }
                Err(error) if error.kind() == io::ErrorKind::NotFound => return Self { text: None, ..notes },
                Err(_) => {}
            }
            if notes.body.is_some() {
                return notes;
            }
        }
        Self { is_unread: true, ..notes }
    }
}

fn set(members: &mut Members, name: &str, value: Value) {
    members.insert(name.to_string(), value);
}

fn number(digits: impl ToString) -> Value {
    Value::Int(digits.to_string().into())
}

/// What the note layer starts from, as JSON: what `body`, the object of the notes
/// file, holds, and what the other files of the review say. `hash` is that of the
/// page file, and `view` the name of this load of it, None once the review is over.
fn write_state(
    reader: &mut Reader<'_>,
    (name, request, position): (&str, &Request, usize),
    mut body: Value,
    hash: String,
    channel: String,
    view: Option<&str>,
) -> String {
    let mut whole = pyvalue::loads(STATE).unwrap_or(Value::Null);
    let Value::Dict(state) = &mut whole else {
        return String::new();
    };
    if let Some(Value::Int(round)) = body.get("tour_seen") {
        // A tour that was seen on another version of the page file is not seen.
        let is_other = body.get("tour_seen_page").and_then(Value::as_str).is_some_and(|page| page != hash);
        let earlier = round.parse::<i128>().ok().filter(|&round| is_other && round > 0).map(|round| round - 1);
        set(state, "seen_round", earlier.map_or_else(|| Value::Int(round.clone()), number));
    }
    let judged = reader.judge_status(name).0.filter(|shown| shown.value().get("judged").is_some_and(is_true));
    let judged = judged.and_then(|shown| pyvalue::loads(&dumps(shown.value(), Form::Line)?));
    if let Some(Value::Dict(saved)) = state.get_mut("saved") {
        read_saved(saved, &mut body, judged);
    }
    set(state, "sends", number(reader.read_sends(name).last().map_or(0, |send| send.number)));
    set(state, "document", number(position));
    set(state, "answer", Value::Str(reader.read_answer_state(name).as_str().into()));
    set(state, "answers", number(reader.read_answers(name, request).files.len()));
    set(state, "page", Value::Str(hash));
    set(state, "channel", Value::Str(channel));
    match view {
        Some(view) => set(state, "view", Value::Str(view.into())),
        None => set(state, "finished", Value::Bool(true)),
    }
    dumps(&whole, Form::Line).unwrap_or_default()
}

/// Moves into `saved` the members of `body` that a page shows, each where it has
/// its kind. `judged` is shown in place of the status that `body` holds.
fn read_saved(saved: &mut Members, body: &mut Value, judged: Option<Value>) {
    let is_text = |value: &Value| matches!(value, Value::Str(_));
    let is_list = |value: &Value| matches!(value, Value::List(_));
    let is_object = |value: &Value| matches!(value, Value::Dict(_));
    if tour_plan(body).is_empty() {
        body.take("tour_plan");
    }
    let kinds: [(&str, fn(&Value) -> bool); 8] = [
        ("notes", is_list),
        ("draft", is_text),
        ("draft_note", is_text),
        ("drafts", is_object),
        ("status", is_object),
        ("tour", is_list),
        ("tour_plan", is_list),
        ("answers", is_object),
    ];
    for (name, fits) in kinds {
        if let Some(value) = body.take(name).filter(fits) {
            set(saved, name, value);
        }
    }
    if let Some(judged) = judged {
        set(saved, "status", judged);
    }
    if let Some(Value::Dict(drafts)) = saved.get_mut("drafts") {
        let wrong: Vec<String> =
            drafts.iter().filter(|(_, draft)| !is_text(draft)).map(|(note, _)| note.clone()).collect();
        for note in wrong {
            drafts.remove(&note);
        }
    }
    set(saved, "widgets", Value::List(take_widgets(body)));
}

/// The records of the widgets that the notes body `body` holds, oldest first.
fn take_widgets(body: &mut Value) -> Vec<Value> {
    let mut held = body.take("widgets");
    let Some(Value::Dict(widgets)) = &mut held else {
        return Vec::new();
    };
    let has_record = |entry: &Value| matches!(entry.get("record"), Some(Value::Dict(_)));
    let entries = widgets.iter().filter(|(_, entry)| has_record(entry));
    let mut by_time: Vec<(String, String)> = entries.map(|(key, entry)| (format_at(entry), key.clone())).collect();
    order::sort_by(&mut by_time, |(a, _), (b, _)| codes(a).cmp(codes(b)));
    by_time.iter().filter_map(|(_, key)| widgets.get_mut(key)?.take("record")).collect()
}

/// The `at` of a widget's entry as Python's `str` writes it.
fn format_at(entry: &Value) -> String {
    match entry.get("at") {
        None => String::new(),
        Some(Value::Str(at)) => at.clone(),
        Some(Value::Null) => "None".to_string(),
        Some(Value::Bool(at)) => if *at { "True" } else { "False" }.to_string(),
        Some(at) => dumps(at, Form::Line).unwrap_or_default(),
    }
}

/// `text`, a page, with the script that names the address of its files and,
/// before the end of its body, the state block and `scripts`, files of `folder`.
fn build_page(text: &str, folder: &Folder, state: Option<String>, scripts: [&str; 3]) -> io::Result<Vec<u8>> {
    let markup = Markup::read(text);
    let open_base = |at| folder.open_file("base.js").map(|file| (at, file));
    let base = markup.find_base_place().map(open_base).transpose()?;
    let opened: Vec<File> = scripts.iter().map(|name| folder.open_file(name)).collect::<io::Result<_>>()?;
    let mut size = text.len();
    for file in opened.iter().chain(base.iter().map(|(_, file)| file)) {
        fault::tick();
        size += file.metadata()?.len() as usize + SCRIPT_OPEN.len() + SCRIPT_CLOSE.len();
    }
    if let Some(state) = &state {
        let raw = state.bytes().filter(|byte| b"<>&".contains(byte)).count();
        size += STATE_OPEN.len() + state.len() + raw * 5 + SCRIPT_CLOSE.len();
    }

    let end = markup.find_body_end();
    let bytes = text.as_bytes();
    // Where both have one place, the base script comes first.
    let (before, after) = if base.as_ref().is_some_and(|(at, _)| *at <= end) { (base, None) } else { (None, base) };
    let mut page = Vec::with_capacity(size);
    let mut written = 0;
    if let Some((at, file)) = before {
        page.extend_from_slice(&bytes[..at]);
        write_script(&mut page, file)?;
        written = at;
    }
    page.extend_from_slice(&bytes[written..end]);
    if let Some(state) = state {
        write_state_block(&mut page, &state);
    }
    for file in opened {
        write_script(&mut page, file)?;
    }
    written = end;
    if let Some((at, file)) = after {
        page.extend_from_slice(&bytes[end..at]);
        write_script(&mut page, file)?;
        written = at;
    }
    page.extend_from_slice(&bytes[written..]);
    Ok(page)
}

/// Appends the script element of `file`.
fn write_script(page: &mut Vec<u8>, mut file: File) -> io::Result<()> {
    page.extend_from_slice(SCRIPT_OPEN.as_bytes());
    fault::tick();
    file.read_to_end(page)?;
    page.extend_from_slice(SCRIPT_CLOSE.as_bytes());
    Ok(())
}

/// Appends the state block. Its JSON has no `<`, `>` or `&`, so no text in it
/// ends the element or opens a comment.
fn write_state_block(page: &mut Vec<u8>, state: &str) {
    page.extend_from_slice(STATE_OPEN.as_bytes());
    for piece in state.split_inclusive(['<', '>', '&']) {
        let plain = piece.trim_end_matches(['<', '>', '&']);
        page.extend_from_slice(plain.as_bytes());
        page.extend_from_slice(match &piece[plain.len()..] {
            "<" => b"\\u003c",
            ">" => b"\\u003e",
            "&" => b"\\u0026",
            _ => b"",
        });
    }
    page.extend_from_slice(SCRIPT_CLOSE.as_bytes());
}

// -- the places in a page -----------------------------------------------------

/// The text of a page, read as `mask_inert` of `reviewserve.py` leaves it: a
/// comment, and an element whose content is no markup, stand for a space.
struct Markup<'a> {
    text: &'a str,
    inert: Vec<Range<usize>>,
}

impl<'a> Markup<'a> {
    fn read(text: &'a str) -> Self {
        let mut inert = Vec::new();
        let mut from = 0;
        while let Some(at) = text[from..].find('<').map(|at| from + at) {
            from = at + 1;
            if let Some(end) = find_inert_end(text, at) {
                inert.push(at..end);
                from = end;
            }
        }
        Self { text, inert }
    }

    /// The end of the part at `at` that is no markup, None for markup.
    fn skip_inert(&self, at: usize) -> Option<usize> {
        let next = self.inert.partition_point(|part| part.end <= at);
        self.inert.get(next).filter(|part| part.start <= at).map(|part| part.end)
    }

    /// The character at `at`, and the place of the one after it.
    fn step(&self, at: usize) -> Option<(char, usize)> {
        if let Some(end) = self.skip_inert(at) {
            return Some((' ', end));
        }
        let c = self.text[at..].chars().next()?;
        Some((c, at + c.len_utf8()))
    }

    /// The first character from `at` on that is no space.
    fn next_char(&self, mut at: usize) -> Option<char> {
        loop {
            let (c, next) = self.step(at)?;
            if !is_space(c) {
                return Some(c);
            }
            at = next;
        }
    }

    /// Where each tag that starts with `open` starts, and where `open` ends in it.
    fn find_tags(&self, open: &'static str) -> impl Iterator<Item = (usize, usize)> {
        self.text.match_indices('<').filter_map(move |(at, _)| {
            let length = match_start(&self.text[at..], open)?;
            self.skip_inert(at).is_none().then_some((at, at + length))
        })
    }

    /// The end of the start tag whose name ends at `at`; a `>` in a quoted
    /// attribute does not end it.
    fn find_tag_end(&self, mut at: usize) -> Option<usize> {
        self.step(at).filter(|&(c, _)| is_space(c) || c == '/' || c == '>')?;
        let mut quote = None;
        loop {
            let (c, next) = self.step(at)?;
            at = next;
            match quote {
                Some(open) if c == open => quote = None,
                Some(_) => {}
                None if c == '>' => return Some(at),
                None => quote = Some(c).filter(|c| matches!(c, '"' | '\'')),
            }
        }
    }

    /// Whether the page sets a base address of its own.
    fn has_base(&self) -> bool {
        let mut read = 0;
        self.find_tags("<base").any(|(start, mut at)| {
            if start < read || self.step(at).is_some_and(|(c, _)| is_word(c)) {
                return false;
            }
            let mut after_space = false;
            while let Some((c, next)) = self.step(at).filter(|&(c, _)| c != '>') {
                if after_space
                    && let Some(length) = match_start(&self.text[at..], "href")
                    && self.next_char(at + length) == Some('=')
                {
                    return true;
                }
                after_space = is_space(c);
                at = next;
            }
            read = at;
            false
        })
    }

    /// Where the script that names the address of the page's files goes in: after
    /// the head's start tag, else that of the html element, else the doctype, else
    /// at the start; None for a page with a base address of its own.
    fn find_base_place(&self) -> Option<usize> {
        if self.has_base() {
            return None;
        }
        let find = |open| self.find_tags(open).find_map(|(_, at)| self.find_tag_end(at));
        Some(["<head", "<html", "<!doctype"].into_iter().find_map(find).unwrap_or(0))
    }

    /// Where the last end tag of a body starts, the end of the page with none.
    fn find_body_end(&self) -> usize {
        let closed = self.find_tags("</body").filter(|&(_, at)| self.next_char(at) == Some('>'));
        closed.last().map_or(self.text.len(), |(at, _)| at)
    }
}

/// The end of the comment, or of the element whose content is no markup, that
/// starts at `at`; None when neither does. One that is not closed ends with the
/// page.
fn find_inert_end(text: &str, at: usize) -> Option<usize> {
    let rest = &text[at..];
    if let Some(inside) = rest.strip_prefix("<!--") {
        return Some(inside.find("-->").map_or(text.len(), |end| at + "<!--".len() + end + "-->".len()));
    }
    let length = RAW_ELEMENTS.iter().find_map(|open| match_start(rest, open))?;
    if rest[length..].chars().next().is_some_and(is_word) {
        return None;
    }
    let inside = &rest[length + rest[length..].find('>')? + 1..];
    let closed = inside.match_indices("</").find_map(|(close, _)| {
        let mut tail = inside[close + 2..].chars();
        let is_named = rest[1..length].chars().all(|c| tail.next().is_some_and(|held| lower(held) == lower(c)));
        let tail = tail.as_str().trim_start_matches(is_space);
        (is_named && tail.starts_with('>')).then(|| text.len() - tail.len() + 1)
    });
    Some(closed.unwrap_or(text.len()))
}

/// The lower case of `c` by which Python's `re` compares a group again.
fn lower(c: char) -> char {
    c.to_lowercase().next().unwrap_or(c)
}

// -- the files beside a page --------------------------------------------------

/// What a `Range` line asks of a file.
enum Span {
    /// The whole file, as for a line that names no single range.
    Whole,
    /// The bytes from the first to the last.
    Part(u64, u64),
    /// No byte the file has.
    Nothing,
}

fn read_range(line: &str, size: u64) -> Span {
    let read = |digits: &str| {
        let is_number = digits.len() <= 18 && digits.bytes().all(|byte| byte.is_ascii_digit());
        // Up to 18 digits fit; none at all reads as no number.
        is_number.then(|| digits.parse::<u64>().ok())
    };
    let asked = strip(line).strip_prefix("bytes=").and_then(|range| range.split_once('-'));
    match asked.and_then(|(first, last)| read(first).zip(read(last))) {
        None | Some((None, None)) => Span::Whole,
        Some((None, Some(count))) if count == 0 || size == 0 => Span::Nothing,
        Some((None, Some(count))) => Span::Part(size.saturating_sub(count), size - 1),
        Some((Some(first), Some(last))) if last < first => Span::Whole,
        Some((Some(first), _)) if first >= size => Span::Nothing,
        Some((Some(first), last)) => Span::Part(first, last.map_or(size - 1, |last| last.min(size - 1))),
    }
}

/// Whether `target` is in the review folder `review` or is the record
/// `SECRET_NAME` beside it. Letter case is ignored, as some disks do.
fn holds_a_secret(target: &Path, review: &Path) -> bool {
    let read_parts = |path: &Path| -> Vec<String> {
        path.components().map(|part| part.as_os_str().to_string_lossy().to_lowercase()).collect()
    };
    let (target, review) = (read_parts(target), read_parts(review));
    let beside = target.split_last().zip(review.split_last());
    target.starts_with(&review)
        || beside.is_some_and(|((name, folder), (_, held))| name == SECRET_NAME && folder == held)
}

/// The file that `path`, the end of an address, names inside `folder`. None for
/// one that its links place outside it, and for one that `holds_a_secret`.
fn find_file(folder: &Path, review: &Path, path: &str) -> Option<PathBuf> {
    let mut target = folder.to_path_buf();
    for part in path.split('/') {
        // Only in a query does `+` stand for a space.
        let part = decode_query(&part.replace('+', "%2B"));
        let part = String::from_utf8_lossy(&part);
        if matches!(&*part, "" | "." | "..") || part.contains(['/', '\\', ':', '\0']) {
            return None;
        }
        target.push(&*part);
    }
    let resolve = |path: &Path| {
        fault::tick();
        fs::canonicalize(path).ok()
    };
    let (folder, target, review) = (resolve(folder)?, resolve(&target)?, resolve(review)?);
    fault::tick();
    (target.starts_with(folder) && !holds_a_secret(&target, &review) && target.is_file()).then_some(target)
}

/// `GET /r/<id>/<i>/<token>/files/<path>`: a file beside the page, or the part of
/// it that is asked for.
fn send_file(call: &mut Call<'_>) -> Result<Served, Answer> {
    let Call { ground: Ground { project, memory, .. }, address, request: http, .. } = call;
    let files = &mut memory.files;
    files.forget(memory.changed.iter().map(String::as_str));
    let listing = files.list_request(&address.id);
    let mut reader = files.read(&listing);
    let (_, request, position) = find_page(&mut reader, address)?;
    // A script that sends the page to a place in it asks for its base address,
    // which names no file. The browser carries the place on.
    if address.rest.is_empty() && http.fetch_mode.as_deref() == Some("navigate") {
        let token = review_token(&project.secret, &address.id);
        let headers = format!("Location: /r/{}/{position}/{token}\r\n", address.id);
        return Ok(Served::Answer(Answer { headers, ..Answer::refusal(303) }));
    }
    // The system places one page sooner than the resolver, which lists each
    // folder above it. A page that is not there still has a folder.
    let written = request.surface.and_then(|held| reader.resolve(Some(held), &request.files[position]));
    fault::tick();
    let page = written.and_then(|path| fs::canonicalize(path).ok()).map(plain);
    let page = page.or_else(|| reader.locate(&request, position)).ok_or_else(not_placed)?;
    let folder = page.parent().ok_or_else(not_found)?;
    let target = find_file(folder, reader.review, &address.rest).ok_or_else(not_found)?;
    let extension = target.extension().map(|end| format!(".{}", end.to_string_lossy().to_lowercase()));
    let extension = extension.ok_or_else(not_found)?;
    let words = project.assets.open().and_then(|folder| read_words(&folder)).map_err(|_| Answer::refusal(500))?;
    let kind = words.get("file_types").and_then(|types| types.get(&extension)?.as_str()).ok_or_else(not_found)?;
    fault::tick();
    let file = File::open(&target).map_err(|_| not_found())?;
    let meta = file.metadata().map_err(|_| not_found())?;
    let size = meta.len();
    let changed = match meta.modified().map(|at| at.duration_since(UNIX_EPOCH)) {
        Ok(Ok(after)) => format!("{:x}", after.as_nanos()),
        Ok(Err(before)) => format!("-{:x}", before.duration().as_nanos()),
        Err(_) => "0".to_string(),
    };
    let tag = format!("\"{changed}-{size:x}\"");

    let mut headers = format!("ETag: {tag}\r\n");
    if CROSS_ORIGIN_READS.contains(&&*extension) {
        headers.push_str("Access-Control-Allow-Origin: null\r\n");
    }
    // `headers` name the type of a file.
    let answer = |status, headers| Answer { kind: "", cache: "no-cache", headers, ..Answer::refusal(status) };
    let held = http.none_match.as_deref().unwrap_or_default();
    if held.split(',').map(strip).any(|held| held == tag || held == "*") {
        return Ok(Served::Answer(answer(304, headers)));
    }
    let is_same = http.if_range.as_ref().is_none_or(|held| *held == tag);
    let span = http.range.as_deref().filter(|_| is_same).map_or(Span::Whole, |line| read_range(line, size));
    let (status, first, count) = match span {
        Span::Whole => (200, 0, size),
        Span::Part(first, last) => {
            headers.push_str(&format!("Content-Range: bytes {first}-{last}/{size}\r\n"));
            (206, first, last - first + 1)
        }
        Span::Nothing => {
            headers.push_str(&format!("Content-Range: bytes */{size}\r\n"));
            return Ok(Served::Answer(answer(416, headers)));
        }
    };
    headers.push_str(&format!("Content-Type: {kind}\r\nAccept-Ranges: bytes\r\n"));
    if extension == ".svg" {
        headers.push_str("Content-Security-Policy: sandbox\r\n");
    }
    let part = FilePart::new(target, file, first, count).map_err(|_| not_found())?;
    Ok(Served::File(answer(status, headers), part))
}

// -- the scripts and styles of a bar ------------------------------------------

/// `GET /static/<digest>.<js|css>`: a script or style, which the digest of its
/// bytes names, so a browser keeps it for as long as it likes.
fn send_asset(call: &mut Call<'_>) -> Result<Served, Answer> {
    let name = &call.address.rest;
    let (digest, extension) = name.split_once('.').ok_or_else(not_found)?;
    let kind = match extension {
        "js" => "text/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        _ => return Err(not_found()),
    };
    if digest.len() != 16 || !digest.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f')) {
        return Err(not_found());
    }
    let file = call.ground.project.assets.open_file(name).map_err(|_| not_found())?;
    let tag = format!("\"{digest}\"");
    let is_held = call.request.none_match.as_ref() == Some(&tag);
    let answer = Answer {
        kind,
        cache: "max-age=31536000, immutable",
        headers: format!("ETag: {tag}\r\n"),
        ..Answer::refusal(if is_held { 304 } else { 200 })
    };
    if is_held {
        return Ok(Served::Answer(answer));
    }
    let size = file.metadata().map_err(|_| not_found())?.len();
    let part = FilePart::new(PathBuf::from(name), file, 0, size).map_err(|_| not_found())?;
    Ok(Served::File(answer, part))
}
