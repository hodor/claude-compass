//! The review bar: its page, the way from one bar to another, and the rest of
//! its waiting list. The markup is that of `bar_html` in `web.py`. The words,
//! the icons and the names of the styles and scripts come from the asset
//! folder, whose own markup is written as it stands.

use std::borrow::Cow;
use std::fmt::{self, Write as _};
use std::fs::File;
use std::io::{self, BufRead, BufReader, Read};
use std::mem;
use std::path::Path;

use crate::assets::BarFiles;
use crate::fault;
use crate::project::Memory;
use crate::proof::review_token;
use crate::pytext::unescape;
use crate::pyvalue::{Form, Value, codes, dumps, from_os, hold, loads, to_os};
use crate::review::{Next, match_start, word_open_questions};
use crate::routes::{Access, Body, Call, Lane, Route, Run, Served, Shape};
use crate::server::{Answer, decode_query, read_review_id};
use crate::status::{AnswerState, word_status};
use crate::waiting::{Project, REQUEST, Reader, Request, Verdict, Waiting, beside, join_words, split_extension, strip};
use crate::waitlist::{WaitingList, is_listed};

pub const ROUTES: &[Route] = &[row("", open_bar), row("waiting", list_waiting)];

const fn row(tail: &'static str, run: Run) -> Route {
    Route { method: "GET", shape: Shape::Bar(tail), access: Access::Token, lane: Lane::Read, body: Body::None, run }
}

const FRAMES: &str = "Content-Security-Policy: frame-ancestors 'self'\r\nX-Frame-Options: SAMEORIGIN\r\n";
/// The first part read of a page to find its title; each further part doubles
/// what is read.
const FIRST_PART: u64 = 4096;
/// About the size of a bar with no document, and what each document adds.
const BAR_SIZE: usize = 10 * 1024;
const PANEL_SIZE: usize = 5 * 1024;

/// The value of the first field `name` of `query` that has one, as the query
/// writes it.
fn read_field<'a>(query: &'a str, name: &str) -> Option<&'a str> {
    let mut fields = query.split('&').filter_map(|field| field.split_once('='));
    fields.find(|(held, value)| !value.is_empty() && decode_query(held) == name.as_bytes()).map(|(_, value)| value)
}

/// Brings the waiting list up to the files of the project.
fn catch_up(memory: &mut Memory) {
    let changed = mem::take(&mut memory.changed);
    memory.files.forget(changed.iter().map(String::as_str));
    memory.list.catch_up(&mut memory.files, changed.is_empty());
}

/// `GET /r/<id>/<token>/waiting?after=<n>`: the reviews that wait after the
/// first `n`, as `{"items": [[id, title]], "count": n}`.
fn list_waiting(call: &mut Call<'_>) -> Result<Served, Answer> {
    let after = decode_query(read_field(&call.request.query, "after").unwrap_or_default());
    let after = String::from_utf8(after)
        .ok()
        .filter(|after| (1..=15).contains(&after.len()) && after.bytes().all(|byte| byte.is_ascii_digit()));
    let after = after.and_then(|after| after.parse().ok()).ok_or_else(|| Answer::refusal(400))?;
    let memory = &mut *call.ground.memory;
    catch_up(memory);
    let own = Some(&*call.address.id);
    let text = |text: &str| Value::Str(text.to_string());
    let items = memory.list.list(own, after).into_iter().filter(|review| is_listed(&review.id));
    let items = items.map(|review| Value::List(vec![text(&review.id), text(&review.title)])).collect();
    let items = dumps(&Value::List(items), Form::Line).unwrap_or_default();
    Ok(Served::Answer(Answer::json(format!(r#"{{"items": {items}, "count": {}}}"#, memory.list.count(own)))))
}

/// `GET /r/<id>/<token>`: the bar, or with `?go=<other>` the way to another one.
fn open_bar(call: &mut Call<'_>) -> Result<Served, Answer> {
    if let Some(target) = read_field(&call.request.query, "go") {
        let request = &call.request;
        // A browser alone sets these, and only as it moves a window or a frame.
        if request.fetch_mode.as_deref() != Some("navigate")
            || !matches!(request.fetch_dest.as_deref(), Some("document" | "iframe"))
        {
            return Err(Answer::refusal_with(403, "this address answers a browser's navigation only"));
        }
        let id = &call.address.id;
        let target = read_review_id(target).filter(|target| leads_to(&mut call.ground.memory.files, id, target));
        let target = target.as_ref().unwrap_or(id);
        let headers = format!("Location: /r/{target}/{}\r\n", review_token(&call.ground.project.secret, target));
        return Ok(Served::Answer(Answer { headers, ..Answer::refusal(303) }));
    }
    let body = make_bar(call)?.into_bytes();
    let answer = Answer { kind: "text/html; charset=utf-8", headers: FRAMES.to_string(), body, ..Answer::refusal(200) };
    Ok(Served::Answer(answer))
}

/// Whether the bar of the review `id` leads to that of `target`: an open review,
/// or the next version of `id`.
fn leads_to(files: &mut Project, id: &str, target: &str) -> bool {
    let listing = files.list_folder();
    let mut reader = files.read(&listing);
    let name = format!("{target}{REQUEST}");
    if reader.request(&name).is_none() {
        return false;
    }
    let own = format!("{id}{REQUEST}");
    !reader.has_ended(&name)
        || reader
            .request(&own)
            .is_some_and(|request| matches!(reader.next_version(&own, &request), Next::Ready(next) if next == target))
}

/// One tab of a bar: a document, or a record together with the page of the same
/// folder and name.
struct Tab {
    /// The place of the document that the controls answer.
    position: usize,
    is_pair: bool,
    /// The place of the page it shows.
    page: Option<usize>,
    /// Its title as markup.
    title: String,
    verdict: Option<Verdict>,
    /// Whether both halves of a pair have the same answer.
    is_settled: bool,
    /// The ids of its questions with no answer.
    open: Vec<Value>,
}

/// The line of a bar that tells its state.
struct Line {
    state: &'static str,
    /// Its words and the address it links to, as markup.
    words: String,
    url: Option<String>,
}

struct Bar<'a> {
    id: &'a str,
    secret: &'a str,
    /// `/r/<id>/<token>`
    address: String,
    /// The object of `words.json`.
    words: &'a Value,
    files: &'a BarFiles,
    /// The title of the review and the name of the project, as markup.
    ask: String,
    project: String,
    tabs: Vec<Tab>,
    line: Line,
    is_reading: bool,
    is_finished: bool,
    /// Whether Compass has a send to answer.
    is_working: bool,
    /// Whether the review waits on the human.
    waits: bool,
    list: &'a WaitingList,
    /// The mark of what the bar shows of its review.
    mark: String,
}

fn make_bar(call: &mut Call<'_>) -> Result<String, Answer> {
    let (project, id) = (call.ground.project, &*call.address.id);
    let memory = &mut *call.ground.memory;
    // The list is read before the folder is, and the mark comes from the listing
    // that the bar is drawn from, so a later change is news to its page.
    catch_up(memory);
    let listing = memory.files.list_folder();
    let mut reader = memory.files.read(&listing);
    let not_found = || Answer::refusal_with(404, "no such review");
    let (name, request) = reader.find(id).ok_or_else(not_found)?;
    if !reader.is_located(&request) {
        return Err(Answer::refusal_with(404, "the review's documents cannot be placed"));
    }
    let assets = project.assets.open().and_then(|folder| Ok((folder.read("words.json")?, folder.list_bar_files()?)));
    let no_assets = |_| Answer::refusal_with(503, "the words and scripts of the bar are not in place");
    let (words, files) = assets.map_err(no_assets)?;
    let words = String::from_utf8(words).ok().and_then(|words| loads(&words)).unwrap_or(Value::Null);

    let mark = reader.mark_bar(&name);
    let is_finished = reader.has_ended(&name);
    let is_reading = request.read_only;
    let address = format!("/r/{id}/{}", review_token(&project.secret, id));
    let is_working = !is_reading && !is_finished && reader.compass_works(&name);
    if !is_reading && !is_finished {
        mark_seen(&reader, &name);
    }
    let title = request.title.as_deref().filter(|title| !strip(title).is_empty()).map(join_words);
    let untitled = if is_reading { "untitled_reading" } else { "untitled_question" };
    let folder = project.vault.parent().and_then(Path::file_name).map(from_os).unwrap_or_default();
    let bar = Bar {
        id,
        secret: &project.secret,
        words: &words,
        files: &files,
        ask: escape(title.as_deref().unwrap_or_else(|| word(&words, untitled))),
        project: escape(strip(&folder)),
        tabs: read_tabs(&mut reader, &name, &request, is_finished, &words),
        line: read_line(&mut reader, &name, &request, is_working, &words, &address),
        address,
        is_reading,
        is_finished,
        is_working,
        waits: reader.waits_on_human(&name, &request),
        list: &memory.list,
        mark,
    };
    let mut out = String::with_capacity(BAR_SIZE + bar.tabs.len() * PANEL_SIZE);
    bar.draw(&mut out).map_err(|_| Answer::refusal(500))?;
    Ok(out)
}

/// Marks the review as shown to the human, once.
fn mark_seen(reader: &Reader<'_>, name: &str) {
    let seen = beside(name, ".seen");
    if !reader.listing.has(&seen) {
        fault::tick();
        // A review that cannot be marked is shown all the same.
        let _ = File::options().append(true).create(true).open(reader.review.join(to_os(&seen)));
    }
}

// What the state line says, in the order of its rules.

fn read_line(
    reader: &mut Reader<'_>,
    name: &str,
    request: &Request,
    is_working: bool,
    words: &Value,
    address: &str,
) -> Line {
    let is_finished = reader.has_ended(name);
    if request.read_only {
        return say_state(words, if is_finished { "closed" } else { "to_read" });
    }
    let following = if is_finished { reader.next_version(name, request) } else { Next::Never };
    if (!is_finished || following == Next::Awaited)
        && let Some(shown) = reader.judge_status(name).0
        && let Some(line) = tell_stalled(shown.value(), words, address)
    {
        return line;
    }
    let activity = reader.working_text(name);
    let activity = activity.map(|text| escape_start(&join_words(&text), limit(words, "activity_chars")));
    if is_finished {
        tell_finished(words, &following, &activity.unwrap_or_default(), address)
    } else {
        tell_open(words, is_working, activity, reader.read_answer_state(name))
    }
}

fn say_state(words: &Value, state: &'static str) -> Line {
    Line { state, words: escape(member(words, "states", state)), url: None }
}

/// The address by which the bar at `address` leads to that of the review `id`,
/// as markup.
fn go_address(address: &str, id: &str) -> String {
    format!("{address}?go={}", escape(id))
}

/// The line of a review that Compass does not work on though it was asked to;
/// None for any other status.
fn tell_stalled(shown: &Value, words: &Value, address: &str) -> Option<Line> {
    let said = word_status(shown, words)?;
    let state = match shown.get("state")?.as_str()? {
        "handed_off" => "handed_off",
        "unheard" => "unheard",
        _ => "stopped",
    };
    let other = shown.get("waiting_on").and_then(Value::as_str).filter(|id| is_listed(id));
    let url = other.map(|id| go_address(address, id) + &escape(word(words, "landing")));
    Some(Line { state, words: escape(&said), url })
}

/// The line of a review that is over, `activity` being what Compass says of its
/// work.
fn tell_finished(words: &Value, following: &Next, activity: &str, address: &str) -> Line {
    match following {
        Next::Never => say_state(words, "closed"),
        Next::Ready(id) => Line { url: Some(go_address(address, id)), ..say_state(words, "ready") },
        Next::Awaited => {
            let mut line = say_state(words, "preparing");
            if !activity.is_empty() {
                line.words.push_str(": ");
                line.words.push_str(activity);
            }
            line
        }
    }
}

/// The line of a review that is not over.
fn tell_open(words: &Value, is_working: bool, activity: Option<String>, answer: AnswerState) -> Line {
    match (activity, answer) {
        (Some(activity), _) if !activity.is_empty() => {
            Line { state: "working", words: format!("Compass is working: {activity}"), url: None }
        }
        (Some(_), _) => say_state(words, "working"),
        _ if is_working => say_state(words, "working"),
        (None, AnswerState::SavedWaiting) => say_state(words, "saved"),
        (None, AnswerState::Taken) => say_state(words, "acting"),
        (None, AnswerState::Idle) => say_state(words, "open"),
    }
}

// The documents.

fn read_tabs(reader: &mut Reader<'_>, name: &str, request: &Request, is_finished: bool, words: &Value) -> Vec<Tab> {
    let count = request.files.len();
    // A page to read has no answer and no question.
    let has_answers = !request.read_only;
    let verdicts = if has_answers { reader.read_answers(name, request).verdicts } else { vec![None; count] };
    let open = if has_answers && !is_finished { reader.open_questions(name, request, 0..count) } else { None };
    let mut open = open.unwrap_or_default();
    let mut tabs = pair_documents(&request.files, &verdicts);
    for tab in &mut tabs {
        let file = &request.files[tab.position];
        let path = reader.resolve(request.surface, file);
        let title = path.and_then(|path| read_document_title(&path, file, limit(words, "title_bytes")).ok());
        tab.title = match title {
            Some(title) if !title.is_empty() => escape_start(&title, limit(words, "title_chars")),
            _ => escape(find_stem(file)),
        };
        // The questions of a record come before those of its page.
        for position in [Some(tab.position), tab.page.filter(|&page| page != tab.position)].into_iter().flatten() {
            if let Some((_, ids)) = open.iter_mut().find(|(at, _)| *at == position) {
                tab.open.extend(mem::take(ids).into_iter().map(Value::Str));
            }
        }
    }
    tabs
}

/// The tabs of the documents `files`, with no titles and no questions: each
/// record is one with the first page of its folder and name that no record has,
/// in the place of the earlier of the two.
fn pair_documents(files: &[String], verdicts: &[Option<Verdict>]) -> Vec<Tab> {
    let kinds: Vec<_> = files.iter().map(|file| split_extension(file)).collect();
    let mut partners = vec![None; files.len()];
    for (record, (stem, kind)) in kinds.iter().enumerate() {
        if !kind.eq_ignore_ascii_case(".md") {
            continue;
        }
        let is_partner = |&page: &usize| {
            kinds[page].0 == *stem && kinds[page].1.eq_ignore_ascii_case(".html") && partners[page].is_none()
        };
        if let Some(page) = (0..files.len()).find(is_partner) {
            partners[record] = Some(page);
            partners[page] = Some(record);
        }
    }
    let make_tab = |(at, partner): (usize, &Option<usize>)| {
        let (position, page) = match *partner {
            Some(partner) if partner < at => return None,
            Some(partner) if kinds[at].1.eq_ignore_ascii_case(".md") => (at, Some(partner)),
            Some(partner) => (partner, Some(at)),
            None => (at, files[at].to_lowercase().ends_with(".html").then_some(at)),
        };
        let halves = [verdicts[position], verdicts[page.unwrap_or(position)]];
        let is_settled = halves[0] == halves[1];
        let verdict = if is_settled {
            halves[0]
        } else {
            Some(Verdict::Changes).filter(|changes| halves.contains(&Some(*changes)))
        };
        Some(Tab {
            position,
            is_pair: partner.is_some(),
            page,
            title: String::new(),
            verdict,
            is_settled,
            open: Vec::new(),
        })
    };
    partners.iter().enumerate().filter_map(make_tab).collect()
}

/// `PurePosixPath(file).stem`.
fn find_stem(file: &str) -> &str {
    let name = file.split('/').rfind(|part| !part.is_empty() && *part != ".").unwrap_or_default();
    match name.rfind('.') {
        Some(dot) if dot > 0 && dot + 1 < name.len() => &name[..dot],
        _ => name,
    }
}

/// The title that the document `file` at `path` gives itself, on one line: the
/// `title` of a record or the `<title>` of a page. Empty for one that has none
/// in its first `most` bytes.
fn read_document_title(path: &Path, file: &str, most: usize) -> io::Result<String> {
    let file = file.to_lowercase();
    let read: fn(io::Take<File>) -> io::Result<String> = match () {
        () if file.ends_with(".md") => read_record_title,
        () if file.ends_with(".html") => read_page_title,
        () => return Ok(String::new()),
    };
    fault::tick();
    read(File::open(path)?.take(most as u64)).map(|title| join_words(&hold(title)))
}

/// The text of the `<title>` of the page `head`, read no further than its end.
fn read_page_title(mut head: io::Take<File>) -> io::Result<String> {
    let mut held = Vec::new();
    loop {
        fault::tick();
        let part = FIRST_PART.max(held.len() as u64);
        let read = head.by_ref().take(part).read_to_end(&mut held)?;
        let title = find_page_title(&String::from_utf8_lossy(&held)).map(unescape);
        if title.is_some() || read == 0 {
            return Ok(title.unwrap_or_default());
        }
    }
}

/// What the pattern `<title[^>]*>(.*?)</title>` of `web.py` finds in `page`.
fn find_page_title(page: &str) -> Option<&str> {
    let find = |text: &str, tag: &str| {
        text.match_indices('<').find_map(|(at, _)| Some((at, at + match_start(&text[at..], tag)?)))
    };
    let rest = &page[find(page, "<title")?.1..];
    let text = &rest[rest.find('>')? + 1..];
    Some(&text[..find(text, "</title>")?.0])
}

/// The member `title` of the frontmatter of the record `head`, as
/// `parse_frontmatter_text` of `vaultlib.py` reads it. Line breaks in it may
/// read as other spaces. Empty when it is no text or the frontmatter has no end.
fn read_record_title(head: io::Take<File>) -> io::Result<String> {
    let mut head = BufReader::new(head);
    let mut line = Vec::new();
    let mut title = String::new();
    // Whether the lines are those of a block, and whether the last member is
    // `title`; None before the first one.
    let (mut in_block, mut in_title) = (false, None);
    let mut is_first = true;
    loop {
        line.clear();
        fault::tick();
        if head.read_until(b'\n', &mut line)? == 0 {
            return Ok(String::new());
        }
        // `\r\n` reads as two ends with an empty line between them, and only as the
        // first does an empty line say anything.
        for raw in String::from_utf8_lossy(&line).split(ends_line) {
            let words = strip(raw);
            if mem::take(&mut is_first) {
                if words != "---" {
                    return Ok(String::new());
                }
                continue;
            }
            if words == "---" && raw.starts_with('-') {
                return Ok(title);
            }
            in_block &= words.is_empty() || raw.starts_with([' ', '\t']);
            if in_block {
                if in_title == Some(true) {
                    title.push(' ');
                    title.push_str(words);
                }
                continue;
            }
            if words.is_empty() || words.starts_with('#') {
                continue;
            }
            if words.starts_with("- ") && in_title.is_some() {
                if in_title == Some(true) {
                    title.clear();
                }
                continue;
            }
            let is_key =
                |key: &str| !key.is_empty() && key.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'_');
            let Some((key, value)) = raw.split_once(':').filter(|(key, _)| is_key(key)) else {
                continue;
            };
            let value = strip(value);
            in_block = matches!(value, ">" | "|" | ">+" | "|+" | ">-" | "|-");
            in_title = Some(key == "title");
            if in_title == Some(true) {
                let is_list = value.starts_with('[') && value.ends_with(']');
                title = if in_block || is_list { String::new() } else { read_scalar(value).into_owned() };
            }
        }
    }
}

/// Whether Python's `str.splitlines` ends a line at `c`.
fn ends_line(c: char) -> bool {
    matches!(c, '\n'..='\r' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}')
}

/// `value` without the quotes around it and their escapes.
fn read_scalar(value: &str) -> Cow<'_, str> {
    let inside = |quote: char| value.strip_prefix(quote)?.strip_suffix(quote);
    if let Some(inner) = inside('\'') {
        return inner.replace("''", "'").into();
    }
    let Some(inner) = inside('"') else {
        return value.into();
    };
    let mut out = String::with_capacity(inner.len());
    let mut chars = inner.chars().peekable();
    while let Some(c) = chars.next() {
        out.push(if c == '\\' { chars.next_if(|next| matches!(next, '"' | '\\')).unwrap_or(c) } else { c });
    }
    out.into()
}

// The markup.

/// The text `key` of the object `words`.
fn word<'a>(words: &'a Value, key: &str) -> &'a str {
    words.get(key).and_then(Value::as_str).unwrap_or_default()
}

/// The text `key` of the object `group` of `words`.
fn member<'a>(words: &'a Value, group: &str, key: &str) -> &'a str {
    words.get(group).map_or("", |group| word(group, key))
}

/// The number `key` of the limits of `words`.
fn limit(words: &Value, key: &str) -> usize {
    words.get("limits").and_then(|limits| limits.get(key)?.as_position()).unwrap_or_default()
}

/// The first `most` characters of the held string `text` as markup, as
/// `html.escape` writes them. Half of a surrogate pair is the replacement
/// character.
fn escape_start(text: &str, most: usize) -> String {
    let mut out = String::with_capacity(text.len());
    for code in codes(text).take(most) {
        match char::from_u32(code).unwrap_or(char::REPLACEMENT_CHARACTER) {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            c => out.push(c),
        }
    }
    out
}

fn escape(text: &str) -> String {
    escape_start(text, usize::MAX)
}

/// `text` when `is_on`, else nothing.
fn only(is_on: bool, text: &str) -> &str {
    if is_on { text } else { "" }
}

impl Bar<'_> {
    fn word(&self, key: &str) -> &str {
        word(self.words, key)
    }

    fn icon(&self, name: &str) -> &str {
        member(self.words, "icons", name)
    }

    fn draw(&self, out: &mut String) -> fmt::Result {
        let Self { ask, project, files, is_reading, is_finished, .. } = self;
        let others = self.list.count(Some(self.id));
        let waits = others + usize::from(self.waits);
        let has_band = matches!(self.line.state, "working" | "preparing");
        out.push_str(
            "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" \
         content=\"width=device-width, initial-scale=1\"><title>",
        );
        if waits > 0 {
            write!(out, "({waits} waiting) ")?;
        }
        if !project.is_empty() {
            write!(out, "{project} - ")?;
        }
        write!(
            out,
            r#"{ask}</title><link rel="stylesheet" href="/static/{}"></head><body{}{}>{}<header class="top">"#,
            if has_band { &files.band_style } else { &files.style },
            only(*is_finished, " data-finished"),
            only(*is_reading, " data-read-only"),
            only(has_band, r#"<div class="review-band" role="status"><span>Compass is working</span></div>"#),
        )?;
        if *is_reading || self.tabs.iter().any(|tab| tab.is_pair) {
            write!(out, r#"<h1 class="review-title" title="{ask}">{ask}</h1>"#)?;
        }
        if !project.is_empty() {
            write!(out, r#"<p class="project" title="Project folder: {project}">{project}</p>"#)?;
        }
        self.draw_line(out)?;
        let of = if *is_reading { "page" } else { "review" };
        write!(out, r#"<div role="tablist" aria-label="Documents of this {of}">"#)?;
        for (at, Tab { position, title, .. }) in self.tabs.iter().enumerate() {
            write!(
                out,
                "<button type=\"button\" role=\"tab\" id=\"tab-{position}\" aria-controls=\"panel-{position}\" \
                 aria-selected=\"{}\" data-document=\"{position}\">{title}</button>",
                at == 0,
            )?;
        }
        write!(out, r#"</div><span class="spacer"></span>{}"#, self.word("deck_nav"))?;
        self.draw_end_button(out)?;
        out.push_str("</header>");
        self.draw_waiting(out, others)?;
        for (at, tab) in self.tabs.iter().enumerate() {
            self.draw_panel(out, tab, at == 0)?;
        }
        if !is_reading {
            out.push_str(r#"<div hidden data-widget-types=""#);
            let types = self.words.get("widget_types").and_then(Value::as_list).unwrap_or_default();
            for (at, name) in types.iter().filter_map(Value::as_str).enumerate() {
                write!(out, "{}{}", only(at > 0, " "), escape(name))?;
            }
            out.push_str(r#""></div>"#);
        }
        let script = if *is_reading { &files.reading_script } else { &files.script };
        write!(out, r#"<script src="/static/{script}"></script></body></html>"#)
    }

    fn draw_line(&self, out: &mut String) -> fmt::Result {
        let Line { state, words, url } = &self.line;
        write!(out, r#"<p class="review-state" role="status" title="{words}" data-state="{state}""#)?;
        let Some(url) = url else {
            return write!(out, ">{words}</p>");
        };
        let link = escape(self.word(if *state == "handed_off" { "waiting_link" } else { "next_link" }));
        write!(out, r#" data-next="{url}">{words} <a href="{url}">{link}</a></p>"#)
    }

    /// The button that ends the review, or that closes a page to read.
    fn draw_end_button(&self, out: &mut String) -> fmt::Result {
        let is_finished = self.is_finished;
        if self.is_reading {
            let label = self.word("close_label");
            write!(
                out,
                "<div class=\"finish\"><button type=\"button\" data-action=\"close\" aria-label=\"{label}\" \
                 title=\"{label}. {}\"{}>{}{label}</button>",
                self.word("close_hint"),
                only(is_finished, " disabled"),
                self.icon("circle-x"),
            )?;
        } else {
            let first = self.tabs.iter().find(|tab| !tab.open.is_empty());
            let label = self.word("finish_label");
            write!(
                out,
                "<div class=\"finish\" data-open-words=\"{}\"><button type=\"button\" class=\"icon-only\" \
                 data-action=\"done\" aria-label=\"{label}\" title=\"{label}{}{}\"{}>{}</button>",
                escape(self.word("open_questions")),
                only(!is_finished, ". "),
                only(!is_finished, self.word("finish_hint")),
                only(is_finished || self.is_working || first.is_some(), " disabled"),
                self.icon("square-check"),
            )?;
            let ids = self.tabs.iter().flat_map(|tab| &tab.open);
            self.draw_open_line(out, "open-questions-all", first.map_or(0, |tab| tab.position), ids)?;
        }
        if is_finished {
            let closed = escape(member(self.words, "states", "closed"));
            write!(out, r#"<p class="finished" role="status">{closed}</p></div>"#)
        } else {
            let note = only(self.is_working, "Compass is working on your send.");
            write!(out, r#"<p class="done-note" role="status">{note}</p></div>"#)
        }
    }

    /// How many questions are open, with a link to the first, in the document at
    /// `position`; hidden with none.
    fn draw_open_line<'v>(
        &self,
        out: &mut String,
        class: &str,
        position: usize,
        ids: impl Iterator<Item = &'v Value> + Clone,
    ) -> fmt::Result {
        let count = ids.clone().count();
        write!(out, r#"<p class="{class}" role="status" data-count="{count}" data-ids="["#)?;
        for (at, id) in ids.enumerate() {
            write!(out, "{}{}", only(at > 0, ", "), escape(&dumps(id, Form::Line).unwrap_or_default()))?;
        }
        let words = if count > 0 { word_open_questions(count, self.words) } else { None };
        write!(
            out,
            "]\"{}><span class=\"open-words\">{}</span> <a href=\"#\" data-go=\"first-question\" \
             data-document=\"{position}\">{}</a></p>",
            only(count == 0, " hidden"),
            escape(&words.unwrap_or_default()),
            self.word("open_go_words"),
        )
    }

    /// The list of the `count` other reviews that wait on the human, the newest
    /// of them as links.
    fn draw_waiting(&self, out: &mut String, count: usize) -> fmt::Result {
        write!(
            out,
            "<nav class=\"waiting-on-you\" data-count=\"{count}\"{} data-seen=\"{}\" data-at=\"{}\" \
             aria-label=\"Reviews waiting on you\"",
            only(self.waits, r#" data-own="1""#),
            self.list.version(),
            self.mark,
        )?;
        if count == 0 {
            out.push_str(" hidden></nav>");
            return Ok(());
        }
        write!(out, "><p>{} ({count})</p><ul>", escape(self.word("waiting_head")))?;
        let landing = escape(self.word("landing"));
        let mut shown = 0;
        for Waiting { id, title, .. } in self.list.list(Some(self.id), 0) {
            if is_listed(id) {
                shown += 1;
                write!(out, r#"<li><a href="{}?go={id}{landing}">{}</a></li>"#, self.address, escape(title))?;
            }
        }
        out.push_str("</ul>");
        if count > shown {
            write!(out, r#"<button type="button">{}</button>"#, self.word("waiting_more"))?;
        }
        out.push_str("</nav>");
        Ok(())
    }

    /// The document of `tab`, with the controls that answer it.
    fn draw_panel(&self, out: &mut String, tab: &Tab, is_selected: bool) -> fmt::Result {
        let Tab { position, title, .. } = tab;
        write!(
            out,
            "<section role=\"tabpanel\" id=\"panel-{position}\" aria-labelledby=\"tab-{position}\" \
             data-document=\"{position}\"{}><div class=\"stage\">",
            only(!is_selected, " hidden"),
        )?;
        if let Some(page) = tab.page {
            let (id, token) = (self.id, self.address.rsplit('/').next().unwrap_or_default());
            write!(
                out,
                r#"<iframe src="/r/{id}/{page}/{token}" title="{title}" sandbox="{}" allow="{}""#,
                self.word("page_sandbox"),
                self.word("page_allow"),
            )?;
            if !self.is_reading {
                write!(out, r#" data-channel="{}""#, make_channel_key(self.secret, id, page))?;
            }
            out.push_str("></iframe></div>");
        } else {
            out.push_str(r#"<div class="decision">"#);
            if !self.is_reading {
                write!(out, r#"<span class="callout">You decide</span><p class="question">{}</p>"#, self.ask)?;
            }
            write!(out, r#"<p class="record">{title}</p></div></div>"#)?;
        }
        if !self.is_reading {
            self.draw_controls(out, tab)?;
        }
        out.push_str("</section>");
        Ok(())
    }

    fn draw_controls(&self, out: &mut String, tab: &Tab) -> fmt::Result {
        let Tab { position, verdict, is_settled, open, .. } = tab;
        let off = only(self.is_finished, " disabled");
        let pencil = self.icon("pencil-line");
        write!(
            out,
            "<div class=\"controls\"><label><span class=\"sr\">What should change?</span><textarea rows=\"1\" \
             placeholder=\"What should change\" data-document=\"{position}\"{off}></textarea></label>\
             <div class=\"answer\">",
        )?;
        let is_approve_off = self.is_finished || !open.is_empty();
        for (word, label, icon, off) in [
            (Verdict::Approved, "approve_label", self.icon("thumbs-up"), only(is_approve_off, " disabled")),
            (Verdict::Changes, "changes_label", pencil, off),
        ] {
            write!(
                out,
                "<button type=\"button\" class=\"icon-only\" data-action=\"{}\" data-document=\"{position}\" \
                 aria-label=\"{label}\" title=\"{label}. {}\"{off}{}>{icon}</button>",
                if word == Verdict::Approved { "approve" } else { "changes" },
                self.word("answer_hint"),
                only(*is_settled && *verdict == Some(word), r#" data-sent="true" aria-disabled="true""#),
                label = self.word(label),
            )?;
        }
        write!(
            out,
            "</div><button type=\"button\" class=\"icon-only\" data-action=\"open\" data-document=\"{position}\" \
             aria-label=\"Open in your Markdown editor\" title=\"Open in your Markdown editor\">{}</button>\
             <button type=\"button\" class=\"edit-here\" data-action=\"edit\" data-document=\"{position}\" \
             title=\"Show the record's Markdown here and edit it\"{off}>{pencil}{}</button><p class=\"state\" \
             role=\"status\" aria-live=\"polite\"",
            self.icon("file-pen-line"),
            self.word("edit_label"),
        )?;
        if let Some(verdict) = verdict {
            let settled = only(!is_settled, r#" data-settled="false""#);
            write!(out, r#" data-phase="sent" data-verdict="{}"{settled}"#, verdict.as_str())?;
        }
        let sent = verdict.map_or("", |verdict| member(self.words, "verdicts", verdict.as_str()));
        write!(out, ">{}</p>", escape(sent))?;
        self.draw_open_line(out, "open-questions", *position, open.iter())?;
        write!(
            out,
            "<p class=\"aside\" role=\"status\"></p></div><div class=\"editor\" hidden data-document=\"{position}\">\
             <div class=\"editor-panes\"><label><span class=\"sr\">Markdown of this record</span>\
             <textarea spellcheck=\"false\" data-document=\"{position}\"></textarea></label>\
             <div class=\"editor-preview\" role=\"region\" aria-label=\"Preview of this Markdown as it will read\" \
             tabindex=\"0\" data-document=\"{position}\"></div></div><div class=\"editor-bar\">\
             <button type=\"button\" data-action=\"save-record\" data-document=\"{position}\">Save</button>\
             <button type=\"button\" data-action=\"reload-record\" data-document=\"{position}\" \
             title=\"Replace the text here with the record as it is now\">Discard my text and reload</button>\
             <button type=\"button\" data-action=\"close-record\" data-document=\"{position}\">Close</button>\
             <p class=\"editor-state\" role=\"status\" aria-live=\"polite\"></p></div></div>",
        )
    }
}

/// The key that the bar's frame of the page at `position` and the page in it
/// share, as `make_channel_key` of `reviewserve.py` makes it.
pub fn make_channel_key(secret: &str, id: &str, position: usize) -> String {
    review_token(secret, &format!("channel\0{id}\0{position}"))
}
