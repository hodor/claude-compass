//! The parts of one review that its files say: its request and documents, the
//! questions of its pages, whether it is over, and the review that follows it.
//! They are the rules of `reviewlib.py`, on the reading of the review folder
//! that `waiting` holds.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use crate::pytext::{is_word, read_number, unescape};
use crate::pyvalue::{self, Members, Value};
use crate::waiting::{REQUEST, REVISE_SECONDS, Reader, Request, Standing, Verdict, beside, stamp_of, stem_of, strip};
use crate::{fault, order};

/// The choice of a question that is explained in words.
const OTHER: &str = "other";
const ANSWER_ID: &str = "data-answer-id=\"";
const ABOUT: &str = "data-about=\"";
const VALUE: &str = "value=\"";
const RADIO: &str = "type=\"radio\"";

/// The review that follows one whose human asked for changes.
#[derive(Debug, PartialEq)]
pub enum Next {
    /// None is to come.
    Never,
    /// Compass has not asked for it yet.
    Awaited,
    /// The review of this id.
    Ready(String),
}

impl Reader<'_> {
    /// The name of the request file of the review `id`, and its request. The error
    /// is None when no request file is of that review, and else says which file
    /// is there and cannot be read.
    pub fn find(&mut self, id: &str) -> Result<(String, Arc<Request>), Option<String>> {
        let name = format!("{id}{REQUEST}");
        let Some(request) = self.request(&name) else {
            fault::tick();
            let is_there = self.review.join(&name).exists();
            return Err(is_there.then(|| self.unread.clone().unwrap_or(name)));
        };
        if request.id.as_ref().and_then(Value::as_str) == Some(id) { Ok((name, request)) } else { Err(None) }
    }

    /// Whether the review of the request file `name` is over: closed, withdrawn
    /// or replaced.
    pub fn has_ended(&mut self, name: &str) -> bool {
        !matches!(self.standing(name, stem_of(name)), Standing::Open(_))
    }

    /// Whether the documents of `request` have a place: it names a surface and
    /// lists at least one, and the project has the folder the surface shows. The
    /// name of a document plays no part.
    pub fn is_located(&self, request: &Request) -> bool {
        let first = request.files.first();
        first.is_some_and(|file| request.surface.is_some() && self.resolve(request.surface, file).is_some())
    }

    /// The resolved path of the document at `position`, None when the request
    /// lists none there or its documents have no place.
    pub fn locate(&mut self, request: &Request, position: usize) -> Option<PathBuf> {
        let path = self.resolve(Some(request.surface?), request.files.get(position)?)?;
        Some(self.resolver.real(&path))
    }

    /// The verdict of each listed document, and whether a newer review took it
    /// over while this one still holds another. A page to read has none.
    #[allow(dead_code)]
    pub fn list_verdicts(&mut self, name: &str, request: &Request) -> Vec<(Option<Verdict>, bool)> {
        if request.read_only {
            return Vec::new();
        }
        let moved =
            if self.is_replaced(name, request) { self.moved(name, request) } else { self.taken_over(name, request) };
        let verdicts = self.read_answers(name, request).verdicts;
        verdicts.into_iter().enumerate().map(|(at, verdict)| (verdict, moved[at])).collect()
    }

    /// The review that follows this one. It is awaited while a document holds
    /// the verdict `changes`, until the time for a revision has passed with
    /// nothing left for Compass to take.
    pub fn next_version(&mut self, name: &str, request: &Request) -> Next {
        let answers = self.read_answers(name, request);
        let changed: Vec<usize> =
            (0..request.files.len()).filter(|&at| answers.verdicts[at] == Some(Verdict::Changes)).collect();
        if changed.is_empty() {
            return Next::Never;
        }
        if let Some(id) = self.find_later(name, request, &changed) {
            return Next::Ready(id);
        }
        let is_late = self.find_last_written(&answers.files).is_some_and(|last| self.now - last >= REVISE_SECONDS);
        if is_late && (self.listing.has(&beside(name, ".closed")) || !self.holds_untaken(name, &answers.files)) {
            return Next::Never;
        }
        Next::Awaited
    }

    /// The id of the newest review with a later stamp that lists one of the
    /// documents at `positions`. A page to read is later only for a page to read.
    fn find_later(&mut self, name: &str, request: &Request, positions: &[usize]) -> Option<String> {
        let (listing, stamp) = (self.listing, stamp_of(name));
        let keys = self.keys(request);
        listing.requests().rev().filter(|other| stamp_of(other) > stamp).find_map(|other| {
            let later = self.request(other).filter(|later| request.read_only || !later.read_only)?;
            let id = later.id.as_ref().and_then(Value::as_str).filter(|id| !id.is_empty())?;
            let held = self.keys(&later);
            positions.iter().any(|&at| keys[at].is_some() && held.contains(&keys[at])).then(|| id.to_string())
        })
    }

    /// `(position, ids)` of each document among `positions` whose page holds a
    /// question with no answer in the document's notes file, the ids in page
    /// order; None when the documents have no place.
    pub fn open_questions(
        &mut self,
        name: &str,
        request: &Request,
        positions: impl Iterator<Item = usize>,
    ) -> Option<Vec<(usize, Vec<String>)>> {
        if !self.is_located(request) {
            return None;
        }
        let list = |at| Some((at, self.find_open_answers(name, request, at))).filter(|(_, ids)| !ids.is_empty());
        Some(positions.filter_map(list).collect())
    }

    /// The ids of the answers that the page at `position` asks for and the
    /// document's notes file does not hold.
    pub fn find_open_answers(&mut self, name: &str, request: &Request, position: usize) -> Vec<String> {
        if !request.is_page(position) {
            return Vec::new();
        }
        let path = self.resolve(request.surface, &request.files[position]);
        let Some(ids) = path.and_then(|path| self.page_questions(path)) else {
            return Vec::new();
        };
        let body = self.object(&beside(name, &format!(".notes.{position}.json")));
        let held = body.as_deref().and_then(|body| body.get("answers"));
        ids.iter().filter(|id| !is_given(held.and_then(|held| held.get(id)))).cloned().collect()
    }
}

/// The sentence that tells how many questions are open, from `words`, the
/// object of `words.json`.
pub fn word_open_questions(count: usize, words: &Value) -> Option<String> {
    let key = if count == 1 { "open_question" } else { "open_questions" };
    Some(words.get(key)?.as_str()?.replace("{n}", &count.to_string()))
}

/// Whether a stored answer holds a choice or a text; the choice `other` counts
/// only with the text that explains it.
fn is_given(answer: Option<&Value>) -> bool {
    let Some(answer) = answer else {
        return false;
    };
    let written = answer.get("text").and_then(Value::as_str).is_some_and(|text| !strip(text).is_empty());
    match answer.get("choice").and_then(Value::as_str).map(strip) {
        Some("" | "-") | None => written,
        Some(choice) => written || choice.to_lowercase() != OTHER,
    }
}

/// The length of `wanted`, a text in lower case, at the start of `text`, matched
/// as Python's `re.I` matches it: the dotted and dotless `i` and the long `s`
/// are letters of it.
pub fn match_start(text: &str, wanted: &str) -> Option<usize> {
    let mut chars = text.chars();
    let matched = wanted.chars().all(|wanted| {
        chars.next().is_some_and(|c| {
            c.eq_ignore_ascii_case(&wanted)
                || (wanted == 'i' && matches!(c, '\u{130}' | '\u{131}'))
                || (wanted == 's' && c == '\u{17f}')
        })
    });
    matched.then(|| text.len() - chars.as_str().len())
}

/// The tags that start with `open` in `page`, such as `<input`, each with the
/// place where it ends.
fn find_tags<'a>(page: &'a str, open: &'a str) -> impl Iterator<Item = (&'a str, usize)> {
    let mut from = 0;
    std::iter::from_fn(move || {
        loop {
            let start = from + page[from..].find('<')?;
            from = start + 1;
            let Some(length) = match_start(&page[start..], open) else {
                continue;
            };
            if page[start + length..].chars().next().is_some_and(is_word) {
                continue;
            }
            from = start + page[start..].find('>')? + 1;
            return Some((&page[start..from], from));
        }
    })
}

/// Whether a word can begin at `at`.
fn starts_word(tag: &str, at: usize) -> bool {
    !tag[..at].chars().next_back().is_some_and(is_word)
}

/// The value of the attribute that `name`, such as `value="`, opens in `tag`.
fn find_attribute<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    tag.match_indices(name).filter(|&(at, _)| starts_word(tag, at)).find_map(|(at, _)| {
        let rest = &tag[at + name.len()..];
        rest.find('"').map(|end| &rest[..end])
    })
}

/// The id of the answer that a `<fieldset>` tag takes.
fn read_answer_id(tag: &str) -> Option<String> {
    let id = find_attribute(tag, ANSWER_ID).filter(|id| !strip(id).is_empty())?;
    Some(pyvalue::hold(unescape(id)))
}

/// The card and the number of the answer to a marked guess, whose id is
/// `<card>.g<number>`.
fn split_guess(id: &str) -> Option<(&str, (usize, String))> {
    let (card, number) = id.strip_suffix('\n').unwrap_or(id).rsplit_once(".g")?;
    Some((card, read_number(number)?))
}

/// The id of each answer of a page, in page order, a card's own answer before
/// its guesses.
pub fn list_answer_ids(page: &str) -> Vec<String> {
    let mut cards: HashMap<String, usize> = HashMap::new();
    let mut listed = Vec::new();
    for (tag, _) in find_tags(page, "<fieldset") {
        let Some(id) = read_answer_id(tag) else {
            continue;
        };
        let (card, number) = split_guess(&id).unwrap_or((&id, (0, String::new())));
        let next = cards.len();
        let place = *cards.entry(card.to_string()).or_insert(next);
        listed.push((place, number, id));
    }
    order::sort_by(&mut listed, |a, b| (a.0, &a.1).cmp(&(b.0, &b.1)));
    listed.into_iter().map(|(_, _, id)| id).collect()
}

/// `{id: {"about", "choices"}}` for each answer of a page, in page order: the
/// words answered and the values of its radio choices. A question, any answer
/// but that of a marked guess, also offers `other`.
pub fn page_fields(page: &str) -> Value {
    let read = |text: &str| pyvalue::hold(unescape(text));
    let mut fields = Members::default();
    for (tag, end) in find_tags(page, "<fieldset") {
        let Some(id) = read_answer_id(tag) else {
            continue;
        };
        let inside = &page[end..];
        let inside = &inside[..inside.find("</fieldset").unwrap_or(inside.len())];
        let is_radio = |tag: &str| {
            tag.char_indices().any(|(at, _)| starts_word(tag, at) && match_start(&tag[at..], RADIO).is_some())
        };
        let mut choices: Vec<String> = find_tags(inside, "<input")
            .filter(|(tag, _)| is_radio(tag))
            .filter_map(|(tag, _)| find_attribute(tag, VALUE).map(read))
            .collect();
        if split_guess(&id).is_none() && choices.iter().all(|choice| choice != OTHER) {
            choices.push(OTHER.to_string());
        }
        let mut field = Members::default();
        field.insert("about".into(), Value::Str(find_attribute(tag, ABOUT).map(read).unwrap_or_default()));
        field.insert("choices".into(), Value::List(choices.into_iter().map(Value::Str).collect()));
        fields.insert(id, Value::Dict(field));
    }
    Value::Dict(fields)
}

#[cfg(test)]
mod tests {
    use std::fs;

    use super::*;
    use crate::pyvalue::{Form, dumps, loads};
    use crate::waiting::Project;
    use crate::waiting::tests::{ID, make_vault, write};

    #[test]
    fn the_fields_of_a_page_are_read_as_reviewlib_reads_them() {
        let page = "<FIELDSET\nclass=\"x\" data-answer-id=\"q&amp;1\" data-about=\"a &lt; b\">\
            <input value=\"yes\" type=\"radio\"><INPUT TYPE=\"Radio\" value=\"n&#111;\">\
            <input type=\"checkbox\" value=\"no\"><input type=\"radio\"><input mytype=\"radio\" value=\"no\">\
            <inputs type=\"radio\" value=\"no\"></fieldset><input type=\"radio\" value=\"outside\">\
            <fieldset data-answer-id=\" \"></fieldset>\
            <fieldset data-answer-id=\"c.g10\"><input type=\"radio\" value=\"sure\"></fieldset>\
            <fieldset x-data-answer-id=\"a\" data-answer-id=\"b\" xdata-about=\"no\">\
            <input type=\"radio\" value=\"other\"></fieldset><fieldsets data-answer-id=\"no\"></fieldsets>\
            <fieldset data-answer-id=\"c.g2\"></fieldset><fieldset data-answer-id=\"c\"></fieldset>\
            <fieldset data-answer-id=\"last\"><input type=\"radio\" value=\"end\">";
        let expected = r#"{"q&1": {"about": "a < b", "choices": ["yes", "no", "other"]}, "#.to_string()
            + r#""c.g10": {"about": "", "choices": ["sure"]}, "a": {"about": "", "choices": ["other"]}, "#
            + r#""c.g2": {"about": "", "choices": []}, "c": {"about": "", "choices": ["other"]}, "#
            + r#""last": {"about": "", "choices": ["end", "other"]}}"#;
        assert_eq!(dumps(&page_fields(page), Form::Line), Some(expected));
        assert_eq!(list_answer_ids(page), ["q&1", "c", "c.g2", "c.g10", "a", "last"]);
    }

    #[test]
    fn the_answers_of_a_page_are_listed_in_a_time_that_grows_with_their_number() {
        let measure = |count: usize| {
            let page: String =
                (0..count).map(|at| format!("<fieldset data-answer-id=\"question-{at}\"></fieldset>")).collect();
            let start = std::time::Instant::now();
            assert_eq!(list_answer_ids(&page).len(), count);
            start.elapsed()
        };
        let least = |count| (0..3).map(|_| measure(count)).min().unwrap();
        // Ten times the questions take a hundred times as long where each is searched for in turn.
        assert!(least(20_000) < least(2_000) * 30);
    }

    #[test]
    fn open_questions_are_worded_by_their_count() {
        let words = loads(include_str!("../assets/words.json")).unwrap();
        assert_eq!(word_open_questions(1, &words).as_deref(), Some("Answer the 1 open question first."));
        assert_eq!(word_open_questions(12, &words).as_deref(), Some("Answer the 12 open questions first."));
        assert_eq!(word_open_questions(1, &Value::Null), None);
    }

    /// Reads the verdicts of the review `id`, `-` for a document with no answer
    /// and `>` before one that moved.
    fn read_verdicts(project: &mut Project, id: &str) -> String {
        let listing = project.list_folder().unwrap();
        let mut reader = project.read(&listing);
        let (name, request) = reader.find(id).unwrap();
        let word = |(verdict, moved): (Option<Verdict>, bool)| {
            format!("{}{} ", if moved { ">" } else { "" }, verdict.map_or("-", Verdict::as_str))
        };
        reader.list_verdicts(&name, &request).into_iter().map(word).collect()
    }

    #[test]
    fn a_document_has_moved_while_the_review_still_holds_another() {
        let vault = make_vault("moved");
        let ask = |id: &str, files: &str, more: &str| {
            let text = format!(r#"{{"id": "{id}", "surface": "web", "files": [{files}], "revisable": true{more}}}"#);
            write(&vault, &format!("tmp/review/{id}.request.json"), &text);
        };
        let (one, two) = (r#"{"file": "specs/a.md"}"#, r#"{"file": "specs/b.md"}"#);
        ask(ID, &format!("{one}, {two}"), "");
        let mut project = Project::open(&vault);
        let answer =
            format!(r#"{{"id": "{ID}", "verdict": "changes", "files": [{{"file": "b", "read": true, "index": 1}}]}}"#);
        write(&vault, &format!("tmp/review/{ID}.verdict.0.json"), &answer);
        assert_eq!(read_verdicts(&mut project, ID), "- changes ");
        ask("20261111T090000-abc002", one, "");
        assert_eq!(read_verdicts(&mut project, ID), ">- changes ", "the first is listed again");
        ask("20261112T090000-abc003", two, "");
        assert_eq!(read_verdicts(&mut project, ID), "- changes ", "each is listed again");
        write(&vault, &format!("tmp/review/{ID}.moved.1"), "");
        assert_eq!(read_verdicts(&mut project, ID), "- >changes ", "one has its marker");
        ask("20261113T090000-abc004", one, r#", "read_only": true"#);
        assert_eq!(read_verdicts(&mut project, "20261113T090000-abc004"), "");
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
