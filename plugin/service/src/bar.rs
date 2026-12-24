//! The review bar: its page, the way from one bar to another, and the rest of
//! its waiting list. The markup is that of `bar_html` in `web.py`. The words,
//! the icons and the names of the styles and scripts come from the asset
//! folder, whose own markup is written as it stands.

use std::fmt::Write;
use std::fs::File;
use std::io::{self, Read};
use std::mem;
use std::path::Path;

use crate::fault;
use crate::pages::{channel_key, refuse_unlisted};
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

pub const ROUTES: &[Route] = &[row("", Lane::Page, open_bar), row("waiting", Lane::Read, list_waiting)];

const fn row(tail: &'static str, lane: Lane, run: Run) -> Route {
    Route { method: "GET", shape: Shape::Bar(tail), access: Access::Token, lane, body: Body::None, run }
}

const FRAMES: &str = "Content-Security-Policy: frame-ancestors 'self'\r\nX-Frame-Options: SAMEORIGIN\r\n";
/// The first part read of a document to find its title; each further part
/// doubles what is read.
const FIRST_PART: usize = 4096;
/// About the size of a bar with no document, and what each document adds.
const BAR_SIZE: usize = 10 * 1024;
const PANEL_SIZE: usize = 5 * 1024;
/// What marks the button of the answer that a document has.
const HELD: &str = r#" data-sent="true" aria-disabled="true""#;

/// The value of the first field `name` of `query` that has one, as the query
/// writes it.
fn read_field<'a>(query: &'a str, name: &str) -> Option<&'a str> {
    let mut fields = query.split('&').filter_map(|field| field.split_once('='));
    fields.find(|(held, value)| !value.is_empty() && decode_query(held) == name.as_bytes()).map(|(_, value)| value)
}

/// `GET /r/<id>/<token>/waiting?after=<n>`: the reviews that wait after the
/// first `n`, as `{"items": [[id, title]], "count": n}`.
fn list_waiting(call: &mut Call<'_>) -> Result<Served, Answer> {
    let after = decode_query(read_field(&call.request.query, "after").unwrap_or_default());
    if !(1..=15).contains(&after.len()) || !after.iter().all(u8::is_ascii_digit) {
        return Err(Answer::refusal_with(400, "after is how many reviews the list holds"));
    }
    let after = after.iter().fold(0, |number, digit| number * 10 + usize::from(digit - b'0'));
    // The names stay for the open pages, which take in more of the changes.
    let Memory { files, list, changed, .. } = &mut *call.ground.memory;
    call.ground.wakes |= if changed.is_empty() {
        list.catch_up(files, true)
    } else {
        list.list_again(files, changed.iter().map(String::as_str)).map_err(refuse_unlisted)?.1
    };
    let own = Some(&*call.address.id);
    let text = |text: &str| Value::Str(text.to_string());
    let items = list.list(own, after).into_iter().filter(|review| is_listed(&review.id));
    let items = items.map(|review| Value::List(vec![text(&review.id), text(&review.title)])).collect();
    let items = dumps(&Value::List(items), Form::Line).unwrap_or_default();
    Ok(Served::Answer(Answer::json(format!(r#"{{"items": {items}, "count": {}}}"#, list.count(own)))))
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
        let memory = &mut *call.ground.memory;
        memory.files.forget(memory.changed.iter().map(String::as_str));
        let target = match read_review_id(target) {
            Some(target) if leads_to(&mut memory.files, id, &target)? => target,
            _ => id.clone(),
        };
        let headers = format!("Location: /r/{target}/{}\r\n", review_token(&call.ground.project.secret, &target));
        return Ok(Served::Answer(Answer { headers, ..Answer::refusal(303) }));
    }
    let body = make_bar(call)?.into_bytes();
    let answer = Answer { kind: "text/html; charset=utf-8", headers: FRAMES.to_string(), body, ..Answer::refusal(200) };
    Ok(Served::Answer(answer))
}

/// Whether the bar of the review `id` leads to that of `target`: an open review,
/// or the next version of `id`.
fn leads_to(files: &mut Project, id: &str, target: &str) -> Result<bool, Answer> {
    let listing = files.list_folder().map_err(refuse_unlisted)?;
    let mut reader = files.read(&listing).in_any_case().for_one();
    let name = format!("{target}{REQUEST}");
    if reader.request(&name).is_none() {
        return Ok(false);
    }
    let own = format!("{id}{REQUEST}");
    let is_next = |reader: &mut Reader<'_>| {
        let request = reader.request(&own);
        request
            .is_some_and(|request| matches!(reader.next_version(&own, &request), Next::Ready(next) if next == target))
    };
    Ok(!reader.has_ended(&name) || is_next(&mut reader))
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

/// The page of a bar as it is written. A template names a value as `{name}`, a
/// text of the asset folder as `{name}` or `{group.name}`, and with an `&` before
/// the name such a text that is written as markup.
struct Sheet<'a> {
    out: String,
    /// The object of `words.json`.
    words: &'a Value,
    /// Each value as markup, by its name.
    values: Vec<(&'static str, String)>,
}

impl Sheet<'_> {
    /// The value `name`, emptied.
    fn renew(&mut self, name: &'static str) -> &mut String {
        let held = self.values.iter().position(|(held, _)| *held == name).unwrap_or_else(|| {
            self.values.push((name, String::new()));
            self.values.len() - 1
        });
        let value = &mut self.values[held].1;
        value.clear();
        value
    }

    /// Sets `name` to `markup`.
    fn set(&mut self, name: &'static str, markup: &str) {
        self.renew(name).push_str(markup);
    }

    /// Sets `name` to the markup of the held string `text`.
    fn set_text(&mut self, name: &'static str, text: &str) {
        escape_into(self.renew(name), text, usize::MAX);
    }

    fn set_number(&mut self, name: &'static str, number: u64) {
        // Writing into a `String` cannot fail.
        let _ = write!(self.renew(name), "{number}");
    }

    /// Writes `template` when `is_on`.
    fn put_if(&mut self, is_on: bool, template: &str) {
        if is_on {
            self.put(template);
        }
    }

    /// Writes `template` with the value of each name in it.
    fn put(&mut self, template: &str) {
        let mut parts = template.split('{');
        self.out.push_str(parts.next().unwrap_or_default());
        for part in parts {
            let (name, rest) = part.split_once('}').unwrap_or((part, ""));
            if let Some((_, value)) = self.values.iter().find(|(held, _)| *held == name) {
                self.out.push_str(value);
            } else if let Some(name) = name.strip_prefix('&') {
                escape_into(&mut self.out, word(self.words, name), usize::MAX);
            } else {
                self.out.push_str(word(self.words, name));
            }
            self.out.push_str(rest);
        }
    }
}

fn make_bar(call: &mut Call<'_>) -> Result<String, Answer> {
    let (project, id) = (call.ground.project, &*call.address.id);
    // The list and the mark come from the listing that the bar is drawn from, so
    // a later change is news to its page. The names stay for the open pages, which
    // take in more of the changes.
    let Memory { files, list, changed, .. } = &mut *call.ground.memory;
    let (listing, is_news) = list.list_again(files, changed.iter().map(String::as_str)).map_err(refuse_unlisted)?;
    call.ground.wakes |= is_news;
    let mut reader = files.read(&listing).in_any_case().for_one();
    let (name, request) = reader.find(id).ok_or_else(|| Answer::refusal_with(404, "no such review"))?;
    if !reader.is_located(&request) {
        return Err(Answer::refusal_with(404, "the review's documents cannot be placed"));
    }
    let read_assets = || {
        let folder = project.assets.open().ok()?;
        let words = String::from_utf8(folder.read("words.json").ok()?).ok()?;
        Some((loads(&words)?, folder.list_bar_files().ok()?))
    };
    let no_assets = || Answer::refusal_with(503, "the words and scripts of the bar are not in place");
    let (words, files) = read_assets().ok_or_else(no_assets)?;

    let mark = reader.mark_bar(&name);
    let is_finished = reader.has_ended(&name);
    let is_reading = request.read_only;
    if !is_reading && !is_finished {
        mark_seen(&reader, &name);
    }
    let is_working = !is_reading && !is_finished && reader.compass_works(&name);
    let token = review_token(&project.secret, id);
    let line = read_line(&mut reader, &name, &request, is_working, &words, &format!("/r/{id}/{token}"));
    let tabs = read_tabs(&mut reader, &name, &request, is_finished, &words);
    let title = request.title.as_deref().filter(|title| !strip(title).is_empty()).map(join_words);
    let untitled = if is_reading { "untitled_reading" } else { "untitled_question" };
    let folder = project.vault.parent().and_then(Path::file_name).map(from_os).unwrap_or_default();
    let folder = strip(&folder);
    let waits = reader.waits_on_human(&name, &request);
    let others = list.count(Some(id));

    let out = String::with_capacity(BAR_SIZE + tabs.len() * PANEL_SIZE);
    let mut sheet = Sheet { out, words: &words, values: Vec::new() };
    sheet.set("id", id);
    sheet.set("token", &token);
    sheet.set_text("ask", title.as_deref().unwrap_or_else(|| word(&words, untitled)));
    sheet.set_text("project", folder);
    sheet.set("finished", if is_finished { " data-finished" } else { "" });
    sheet.set("reading", if is_reading { " data-read-only" } else { "" });
    sheet.set("of", if is_reading { "page" } else { "review" });
    let has_band = matches!(line.state, "working" | "preparing");
    sheet.set("style", if has_band { &files.band_style } else { &files.style });
    sheet.set("script", if is_reading { &files.reading_script } else { &files.script });
    sheet.set_number("waits", others as u64 + u64::from(waits));
    sheet.set_number("seen", list.version());
    sheet.set("mark", &mark);
    sheet.set("own", if waits { r#" data-own="1""# } else { "" });
    let types = words.get("widget_types").and_then(Value::as_list).unwrap_or_default();
    let types: Vec<&str> = types.iter().filter_map(Value::as_str).collect();
    sheet.set_text("types", &types.join(" "));

    sheet.put(concat!(
        r#"<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" "#,
        r#"content="width=device-width, initial-scale=1"><title>"#,
    ));
    sheet.put_if(others > 0 || waits, "({waits} waiting) ");
    sheet.put_if(!folder.is_empty(), "{project} - ");
    sheet.put(r#"{ask}</title><link rel="stylesheet" href="/static/{style}"></head><body{finished}{reading}>"#);
    sheet.put_if(has_band, r#"<div class="review-band" role="status"><span>Compass is working</span></div>"#);
    sheet.put(r#"<header class="top">"#);
    let has_title = is_reading || tabs.iter().any(|tab| tab.is_pair);
    sheet.put_if(has_title, r#"<h1 class="review-title" title="{ask}">{ask}</h1>"#);
    let project_line = r#"<p class="project" title="Project folder: {project}">{project}</p>"#;
    sheet.put_if(!folder.is_empty(), project_line);
    draw_line(&mut sheet, &line);
    sheet.put(r#"<div role="tablist" aria-label="Documents of this {of}">"#);
    for (at, tab) in tabs.iter().enumerate() {
        sheet.set_number("position", tab.position as u64);
        sheet.set("title", &tab.title);
        sheet.set("selected", if at == 0 { "true" } else { "false" });
        sheet.put(concat!(
            r#"<button type="button" role="tab" id="tab-{position}" aria-controls="panel-{position}" "#,
            r#"aria-selected="{selected}" data-document="{position}">{title}</button>"#,
        ));
    }
    sheet.put(r#"</div><span class="spacer"></span>{deck_nav}"#);
    draw_end_button(&mut sheet, &tabs, is_reading, is_finished, is_working);
    sheet.put("</header>");
    draw_waiting(&mut sheet, list, id, others);
    for (at, tab) in tabs.iter().enumerate() {
        if let Some(page) = tab.page.filter(|_| !is_reading) {
            sheet.set("key", &channel_key(&project.secret, id, page));
        }
        draw_panel(&mut sheet, tab, at == 0, is_reading, is_finished);
    }
    sheet.put_if(!is_reading, r#"<div hidden data-widget-types="{types}"></div>"#);
    sheet.put(r#"<script src="/static/{script}"></script></body></html>"#);
    Ok(sheet.out)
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
    Line { state, words: escape(word(words, &format!("states.{state}"))), url: None }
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
    let state = match answer {
        _ if is_working || activity.is_some() => "working",
        AnswerState::SavedWaiting => "saved",
        AnswerState::Taken => "acting",
        AnswerState::Idle => "open",
    };
    match activity.filter(|activity| !activity.is_empty()) {
        Some(activity) => Line { state, words: format!("Compass is working: {activity}"), url: None },
        None => say_state(words, state),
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
/// in its first `most` bytes. No part after the one it ends in is read.
fn read_document_title(path: &Path, file: &str, most: usize) -> io::Result<String> {
    let file = file.to_lowercase();
    let find: fn(&str, bool) -> Option<String> = match () {
        () if file.ends_with(".md") => find_record_title,
        () if file.ends_with(".html") => find_page_title,
        () => return Ok(String::new()),
    };
    fault::tick();
    let mut document = File::open(path)?;
    let mut held = Vec::new();
    loop {
        fault::tick();
        let part = held.len().max(FIRST_PART).min(most - held.len());
        held.reserve_exact(part);
        let is_whole = document.by_ref().take(part as u64).read_to_end(&mut held)? < part || held.len() == most;
        let title = find(&String::from_utf8_lossy(&held), is_whole);
        if title.is_some() || is_whole {
            return Ok(join_words(&hold(title.unwrap_or_default())));
        }
    }
}

/// What the pattern `<title[^>]*>(.*?)</title>` of `web.py` finds in `page`, a
/// page or its start.
fn find_page_title(page: &str, _: bool) -> Option<String> {
    let find = |text: &str, tag: &str| {
        text.match_indices('<').find_map(|(at, _)| Some((at, at + match_start(&text[at..], tag)?)))
    };
    let rest = &page[find(page, "<title")?.1..];
    let text = &rest[rest.find('>')? + 1..];
    Some(unescape(&text[..find(text, "</title>")?.0]))
}

/// The member `title` of the frontmatter that opens `record`, as
/// `parse_frontmatter_text` of `vaultlib.py` reads it; line breaks in it may
/// read as other spaces. Empty when the record opens with no frontmatter or the
/// member is no text; None when the frontmatter has no end here. `record` is the
/// start of one unless it `is_whole`.
fn find_record_title(record: &str, is_whole: bool) -> Option<String> {
    let mut lines = record.split(ends_line).peekable();
    let mut title = String::new();
    // Whether the lines are those of a block, and whether the last member is
    // `title`; None before the first one.
    let (mut in_block, mut in_title) = (false, None);
    let mut is_first = true;
    while let Some(raw) = lines.next() {
        if lines.peek().is_none() && !is_whole {
            return None;
        }
        let words = strip(raw);
        if mem::take(&mut is_first) {
            if words != "---" {
                return Some(title);
            }
            continue;
        }
        if words == "---" && raw.starts_with('-') {
            return Some(title);
        }
        // The empty line that `\r\n` reads as is blank, which ends nothing.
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
            title = if in_block || is_list { String::new() } else { read_scalar(value) };
        }
    }
    None
}

/// Whether Python's `str.splitlines` ends a line at `c`.
fn ends_line(c: char) -> bool {
    matches!(c, '\n'..='\r' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}')
}

/// `value` without the quotes around it and their escapes.
fn read_scalar(value: &str) -> String {
    let inside = |quote: char| value.strip_prefix(quote)?.strip_suffix(quote);
    if let Some(inner) = inside('\'') {
        return inner.replace("''", "'");
    }
    let Some(inner) = inside('"') else {
        return value.to_string();
    };
    let mut out = String::with_capacity(inner.len());
    let mut chars = inner.chars().peekable();
    while let Some(c) = chars.next() {
        out.push(if c == '\\' { chars.next_if(|next| matches!(next, '"' | '\\')).unwrap_or(c) } else { c });
    }
    out
}

// The markup.

/// The text that `name` names in the object `words`: a member, or a member of a
/// group as `group.member`.
fn word<'a>(words: &'a Value, name: &str) -> &'a str {
    name.split('.').try_fold(words, |held, key| held.get(key)).and_then(Value::as_str).unwrap_or_default()
}

/// The number `key` of the limits in `words`.
fn limit(words: &Value, key: &str) -> usize {
    words.get("limits").and_then(|limits| limits.get(key)?.as_position()).unwrap_or_default()
}

/// Appends the first `most` characters of the held string `text` as markup, as
/// `html.escape` writes them. Half of a surrogate pair is a `?`, as in the
/// answers of `reviewserve.py`.
fn escape_into(out: &mut String, text: &str, most: usize) {
    for code in codes(text).take(most) {
        match char::from_u32(code).unwrap_or('?') {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            c => out.push(c),
        }
    }
}

fn escape_start(text: &str, most: usize) -> String {
    let mut out = String::new();
    escape_into(&mut out, text, most);
    out
}

fn escape(text: &str) -> String {
    escape_start(text, usize::MAX)
}

fn draw_line(sheet: &mut Sheet<'_>, line: &Line) {
    sheet.set("state", line.state);
    sheet.set("said", &line.words);
    sheet.put(r#"<p class="review-state" role="status" title="{said}" data-state="{state}""#);
    if let Some(url) = &line.url {
        sheet.set("url", url);
        sheet.put(r#" data-next="{url}">{said} <a href="{url}">"#);
        sheet.put(if line.state == "handed_off" { "{&waiting_link}</a></p>" } else { "{&next_link}</a></p>" });
    } else {
        sheet.put(">{said}</p>");
    }
}

/// The button that ends the review, or that closes a page to read.
fn draw_end_button(sheet: &mut Sheet<'_>, tabs: &[Tab], is_reading: bool, is_finished: bool, is_working: bool) {
    let ids: Vec<&Value> = tabs.iter().flat_map(|tab| &tab.open).collect();
    sheet.set("off", if is_finished || is_working || !ids.is_empty() { " disabled" } else { "" });
    if is_reading {
        sheet.put(concat!(
            r#"<div class="finish"><button type="button" data-action="close" aria-label="{close_label}" "#,
            r#"title="{close_label}. {close_hint}"{off}>{icons.circle-x}{close_label}</button>"#,
        ));
    } else {
        sheet.put(concat!(
            r#"<div class="finish" data-open-words="{&open_questions}"><button type="button" class="icon-only" "#,
            r#"data-action="done" aria-label="{finish_label}" title="{finish_label}"#,
        ));
        sheet.put_if(!is_finished, ". {finish_hint}");
        sheet.put(r#""{off}>{icons.square-check}</button>"#);
        let first = tabs.iter().find(|tab| !tab.open.is_empty());
        sheet.set_number("position", first.map_or(0, |tab| tab.position as u64));
        draw_open_line(sheet, "open-questions-all", &ids);
    }
    if is_finished {
        sheet.put(r#"<p class="finished" role="status">{&states.closed}</p></div>"#);
    } else {
        sheet.put(r#"<p class="done-note" role="status">"#);
        sheet.put_if(is_working, "Compass is working on your send.");
        sheet.put("</p></div>");
    }
}

/// How many questions are open, the ones of the names `ids`, with a link to the
/// first, in the document at `position`; hidden with none.
fn draw_open_line(sheet: &mut Sheet<'_>, class: &str, ids: &[&Value]) {
    let count = ids.len();
    let words = if count > 0 { word_open_questions(count, sheet.words) } else { None };
    sheet.set("class", class);
    sheet.set_number("count", count as u64);
    let ids: Vec<String> = ids.iter().filter_map(|id| dumps(id, Form::Line)).collect();
    sheet.set_text("ids", &ids.join(", "));
    sheet.set_text("asked", &words.unwrap_or_default());
    sheet.set("hidden", if count == 0 { " hidden" } else { "" });
    sheet.put(concat!(
        r#"<p class="{class}" role="status" data-count="{count}" data-ids="[{ids}]"{hidden}>"#,
        r##"<span class="open-words">{asked}</span> <a href="#" data-go="first-question" "##,
        r#"data-document="{position}">{open_go_words}</a></p>"#,
    ));
}

/// The list of the `count` reviews but `own` that wait on the human, the newest
/// of them as links.
fn draw_waiting(sheet: &mut Sheet<'_>, list: &WaitingList, own: &str, count: usize) {
    sheet.set_number("count", count as u64);
    sheet.put(concat!(
        r#"<nav class="waiting-on-you" data-count="{count}"{own} data-seen="{seen}" data-at="{mark}" "#,
        r#"aria-label="Reviews waiting on you""#,
    ));
    if count == 0 {
        return sheet.put(" hidden></nav>");
    }
    sheet.put("><p>{&waiting_head} ({count})</p><ul>");
    let mut shown = 0;
    for Waiting { id, title, .. } in list.list(Some(own), 0) {
        if is_listed(id) {
            shown += 1;
            sheet.set("other", id);
            sheet.set_text("title", title);
            sheet.put(r#"<li><a href="/r/{id}/{token}?go={other}{&landing}">{title}</a></li>"#);
        }
    }
    sheet.put("</ul>");
    sheet.put_if(count > shown, r#"<button type="button">{waiting_more}</button>"#);
    sheet.put("</nav>");
}

/// The document of `tab`, with the controls that answer it.
fn draw_panel(sheet: &mut Sheet<'_>, tab: &Tab, is_selected: bool, is_reading: bool, is_finished: bool) {
    sheet.set_number("position", tab.position as u64);
    sheet.set("title", &tab.title);
    sheet.set("hidden", if is_selected { "" } else { " hidden" });
    sheet.put(concat!(
        r#"<section role="tabpanel" id="panel-{position}" aria-labelledby="tab-{position}" "#,
        r#"data-document="{position}"{hidden}><div class="stage">"#,
    ));
    if let Some(page) = tab.page {
        sheet.set_number("page", page as u64);
        sheet.put(
            r#"<iframe src="/r/{id}/{page}/{token}" title="{title}" sandbox="{&page_sandbox}" allow="{&page_allow}""#,
        );
        sheet.put_if(!is_reading, r#" data-channel="{key}""#);
        sheet.put("></iframe></div>");
    } else {
        sheet.put(r#"<div class="decision">"#);
        let ask = r#"<span class="callout">You decide</span><p class="question">{ask}</p>"#;
        sheet.put_if(!is_reading, ask);
        sheet.put(r#"<p class="record">{title}</p></div></div>"#);
    }
    if is_reading {
        return sheet.put("</section>");
    }

    let held_by = |word| if tab.is_settled && tab.verdict == Some(word) { HELD } else { "" };
    sheet.set("off", if is_finished { " disabled" } else { "" });
    sheet.set("approve_off", if is_finished || !tab.open.is_empty() { " disabled" } else { "" });
    sheet.set("approved", held_by(Verdict::Approved));
    sheet.set("changed", held_by(Verdict::Changes));
    sheet.put(concat!(
        r#"<div class="controls"><label><span class="sr">What should change?</span><textarea rows="1" "#,
        r#"placeholder="What should change" data-document="{position}"{off}></textarea></label>"#,
        r#"<div class="answer"><button type="button" class="icon-only" data-action="approve" "#,
        r#"data-document="{position}" aria-label="{approve_label}" "#,
        r#"title="{approve_label}. {answer_hint}"{approve_off}{approved}>{icons.thumbs-up}</button>"#,
        r#"<button type="button" class="icon-only" data-action="changes" data-document="{position}" "#,
        r#"aria-label="{changes_label}" "#,
        r#"title="{changes_label}. {answer_hint}"{off}{changed}>{icons.pencil-line}</button></div>"#,
        r#"<button type="button" class="icon-only" data-action="open" data-document="{position}" "#,
        r#"aria-label="Open in your Markdown editor" "#,
        r#"title="Open in your Markdown editor">{icons.file-pen-line}</button><button type="button" "#,
        r#"class="edit-here" data-action="edit" data-document="{position}" "#,
        r#"title="Show the record's Markdown here and edit it"{off}>{icons.pencil-line}{edit_label}</button>"#,
        r#"<p class="state" role="status" aria-live="polite""#,
    ));
    sheet.put(match tab.verdict {
        Some(Verdict::Approved) => r#" data-phase="sent" data-verdict="approved""#,
        Some(Verdict::Changes) => r#" data-phase="sent" data-verdict="changes""#,
        None => "",
    });
    sheet.put_if(tab.verdict.is_some() && !tab.is_settled, r#" data-settled="false""#);
    sheet.put(match tab.verdict {
        Some(Verdict::Approved) => ">{&verdicts.approved}</p>",
        Some(Verdict::Changes) => ">{&verdicts.changes}</p>",
        None => "></p>",
    });
    draw_open_line(sheet, "open-questions", &tab.open.iter().collect::<Vec<_>>());
    sheet.put(concat!(
        r#"<p class="aside" role="status"></p></div><div class="editor" hidden data-document="{position}">"#,
        r#"<div class="editor-panes"><label><span class="sr">Markdown of this record</span>"#,
        r#"<textarea spellcheck="false" data-document="{position}"></textarea></label><div class="editor-preview" "#,
        r#"role="region" aria-label="Preview of this Markdown as it will read" tabindex="0" "#,
        r#"data-document="{position}"></div></div><div class="editor-bar"><button type="button" "#,
        r#"data-action="save-record" data-document="{position}">Save</button><button type="button" "#,
        r#"data-action="reload-record" data-document="{position}" "#,
        r#"title="Replace the text here with the record as it is now">Discard my text and reload</button>"#,
        r#"<button type="button" data-action="close-record" data-document="{position}">Close</button>"#,
        r#"<p class="editor-state" role="status" aria-live="polite"></p></div></div></section>"#,
    ));
}
