//! What the service knows of an open page: what was saved in its session, the
//! notes it renamed, and the notes file as the page was served. It is what
//! `Page` of `reviewserve.py` holds. A session belongs to a review and the
//! place of a document in it, and both lanes take it by its mutex.
#![allow(dead_code)]

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError, TryLockError};
use std::time::{Duration, Instant};

use sha2::{Digest, Sha256};

use crate::pyvalue::{Form, Value, dumps};
use crate::{fault, order};

/// The start of a SHA-256, by which two texts are told apart without keeping
/// them.
pub type Mark = [u8; 16];

/// The marks of what a page holds of each note, by the note's id.
pub type Known = HashMap<String, HashSet<Mark>>;

/// How long a look at a session that another thread holds rests before the next.
const REST: Duration = Duration::from_millis(5);

pub fn mark(text: &str) -> Mark {
    let mut mark = Mark::default();
    mark.copy_from_slice(&Sha256::digest(text)[..16]);
    mark
}

/// `value` as `json.dumps` writes it, `null` for none.
fn dump(value: Option<&Value>, form: Form) -> String {
    value.and_then(|value| dumps(value, form)).unwrap_or_else(|| "null".to_string())
}

/// Whether Python takes `value` for true.
pub fn is_true(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Int(digits) => &**digits != "0",
        Value::Float(value) => *value != 0.0,
        Value::Str(text) => !text.is_empty(),
        Value::List(items) => !items.is_empty(),
        Value::Dict(members) => !members.is_empty(),
    }
}

/// What makes two messages one: the author and the time, else the whole.
pub fn message_key(message: &Value) -> Mark {
    let part = |name| message.get(name).filter(|value| is_true(value));
    match (part("author"), part("at")) {
        (Some(author), Some(at)) => {
            mark(&format!("[{}, {}]", dump(Some(author), Form::Sorted), dump(Some(at), Form::Sorted)))
        }
        _ => mark(&dump(Some(message), Form::Sorted)),
    }
}

/// The marks of what `note` holds that a page must be told of: one for each
/// message, and one for its confidence as last set or cleared.
pub fn note_keys(note: &Value) -> HashSet<Mark> {
    let messages = note.get("messages").and_then(Value::as_list).unwrap_or_default();
    let mut keys: HashSet<Mark> = messages.iter().map(message_key).collect();
    if let Some(confidence) = note.get("confidence") {
        let at = dump(note.get("confidence_at"), Form::Line);
        keys.insert(mark(&format!("[\"confidence\", {}, {at}]", dump(Some(confidence), Form::Line))));
    }
    keys
}

fn id_of(note: &Value) -> Option<&str> {
    note.get("id").and_then(Value::as_str)
}

/// Adds the marks of each of `notes` to `known`.
pub fn remember_notes(known: &mut Known, notes: &[Value]) {
    for note in notes {
        if let Some(id) = id_of(note) {
            known.entry(id.to_string()).or_default().extend(note_keys(note));
        }
    }
}

/// Whether `notes` holds a note, or a message or confidence of one, that none of
/// `knowns` has.
pub fn holds_more(notes: &[Value], knowns: &[&Known]) -> bool {
    notes.iter().filter(|note| matches!(note, Value::Dict(_))).any(|note| {
        let held: Vec<_> = knowns.iter().filter_map(|known| known.get(id_of(note)?)).collect();
        held.is_empty() || note_keys(note).iter().any(|key| !held.iter().any(|keys| keys.contains(key)))
    })
}

/// The `tour_plan` of a notes body: the document position of each step of the
/// review's tour, empty when it holds none.
pub fn tour_plan(body: &Value) -> Vec<usize> {
    let plan = body.get("tour_plan").and_then(Value::as_list).unwrap_or_default();
    plan.iter().map(Value::as_position).collect::<Option<_>>().unwrap_or_default()
}

/// What tells one stored tour from another: its steps and its plan.
pub fn tour_key(body: Option<&Value>) -> Mark {
    let steps = body.and_then(|body| body.get("tour")).filter(|tour| tour.as_list().is_some());
    let steps = steps.map_or_else(|| "[]".to_string(), |steps| dump(Some(steps), Form::Sorted));
    mark(&format!("[{steps}, {:?}]", body.map(tour_plan).unwrap_or_default()))
}

/// Whether `text` can name a page load: 8 to 40 letters and digits.
pub fn is_view(text: &str) -> bool {
    (8..=40).contains(&text.len()) && text.bytes().all(|byte| byte.is_ascii_alphanumeric())
}

/// The page's id and the file's of each note that the page load `view` knows by
/// an id of its own, as `pages`, the `page_ids` of a notes file, holds them.
pub fn page_ids<'a>(pages: Option<&'a Value>, view: &str) -> Vec<(&'a str, &'a str)> {
    let Some(Value::Dict(ids)) = pages.and_then(|pages| pages.get(view)) else {
        return Vec::new();
    };
    ids.iter().filter_map(|(id, file_id)| Some((id.as_str(), file_id.as_str()?))).collect()
}

/// The `notes` of the file as a page knows them whose ids for them are `ids`, its
/// own id and the file's: a note under a renamed id carries the page's id, and one
/// holding an id the page uses for another note is left out.
pub fn frame_notes(ids: &[(&str, &str)], notes: Vec<Value>) -> Vec<Value> {
    let back: HashMap<&str, &str> = ids.iter().map(|&(page, file)| (file, page)).collect();
    let own: HashSet<&str> = ids.iter().map(|&(page, _)| page).collect();
    let mut shown = Vec::with_capacity(notes.len());
    for mut note in notes {
        let id = id_of(&note).map(str::to_string);
        match (&mut note, id.as_deref().and_then(|id| back.get(id))) {
            (Value::Dict(members), Some(page)) => members.insert("id".to_string(), Value::Str(page.to_string())),
            _ if id.is_some_and(|id| own.contains(id.as_str())) => continue,
            _ => {}
        }
        shown.push(note);
    }
    shown
}

/// A move that a note proposes.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Proposal {
    pub note: String,
    pub card: String,
    /// Its time as JSON.
    at: String,
}

/// The moves that `notes` propose, each once and in order.
pub fn proposals_of(notes: &[Value]) -> Vec<Proposal> {
    let read = |note: &Value| {
        let proposal = note.get("proposal")?;
        let card = proposal.get("card_id")?.as_str()?.to_string();
        Some(Proposal { note: id_of(note)?.to_string(), card, at: dump(proposal.get("at"), Form::Line) })
    };
    let mut proposals: Vec<Proposal> = notes.iter().filter_map(read).collect();
    order::sort(&mut proposals);
    proposals.dedup();
    proposals
}

/// One open page.
pub struct Page {
    /// The highest revision saved of the notes, and that of the draft of each note
    /// by the page's id of it.
    pub notes_rev: Option<u64>,
    pub draft_revs: Vec<(String, u64)>,
    /// The JSON of each note as the page last had it, by the page's id of it.
    pub base: HashMap<String, String>,
    pub known: Known,
    /// The notes file as the page was served, None for one that was not there.
    pub text: Option<Mark>,
    /// The mark of its status, of its tour, and the moves it proposed.
    pub status: Mark,
    pub tour: Mark,
    pub proposals: Vec<Proposal>,
    /// The answers of the page and their choices, once they are read.
    pub fields: Option<Arc<Value>>,
}

impl Page {
    /// The session of a page served with the notes file `text`, whose object is
    /// `body`, one that holds a list of notes.
    pub fn new(text: Option<&str>, body: Option<&Value>) -> Self {
        let mut page = Self {
            notes_rev: None,
            draft_revs: Vec::new(),
            base: HashMap::new(),
            known: Known::new(),
            text: text.map(mark),
            status: mark("null"),
            tour: tour_key(body.filter(|body| body.get("tour").is_some_and(|tour| tour.as_list().is_some()))),
            proposals: Vec::new(),
            fields: None,
        };
        if let Some(body) = body {
            let notes = body.get("notes").and_then(Value::as_list).unwrap_or_default();
            page.keep(notes);
            page.proposals = proposals_of(notes);
            if let Some(status @ Value::Dict(_)) = body.get("status") {
                page.status = mark(&dump(Some(status), Form::Sorted));
            }
        }
        page
    }

    /// Takes `notes` as the ones the page has now.
    pub fn keep(&mut self, notes: &[Value]) {
        for note in notes {
            if let Some(id) = id_of(note) {
                self.base.insert(id.to_string(), dump(Some(note), Form::Line));
            }
        }
        remember_notes(&mut self.known, notes);
    }
}

impl Default for Page {
    fn default() -> Self {
        Self::new(None, None)
    }
}

/// How many named loads of one document have a session.
const VIEWS_HELD: usize = 16;

/// The sessions of one document: that of the pages which give no name, and those
/// of the loads that have one, the newest last.
struct Loads {
    review: String,
    position: usize,
    unnamed: Arc<Mutex<Page>>,
    named: Vec<(String, Arc<Mutex<Page>>)>,
}

impl Loads {
    /// Adds the load `view`; the oldest one goes when there are too many.
    fn add(&mut self, view: &str, page: Page) -> Arc<Mutex<Page>> {
        if self.named.len() == VIEWS_HELD {
            self.named.remove(0);
        }
        let page = Arc::new(Mutex::new(page));
        self.named.push((view.to_string(), Arc::clone(&page)));
        page
    }
}

/// Those of the document at `position` of the review `id`, begun when it has none.
fn loads_of<'a>(held: &'a mut Vec<Loads>, id: &str, position: usize) -> &'a mut Loads {
    let at = held.iter().position(|loads| loads.position == position && loads.review == id);
    let at = at.unwrap_or_else(|| {
        held.push(Loads { review: id.to_string(), position, unnamed: Arc::default(), named: Vec::new() });
        held.len() - 1
    });
    &mut held[at]
}

/// The page sessions of one project, by review and position.
#[derive(Default)]
pub struct Sessions(Mutex<Vec<Loads>>);

impl Sessions {
    fn lock(&self) -> MutexGuard<'_, Vec<Loads>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The session of the page load `view`, "" for the pages that give no name and
    /// share one, of the document at `position` of the review `id`. One that is not
    /// held begins empty, as after the service began anew.
    pub fn get(&self, id: &str, position: usize, view: &str) -> Arc<Mutex<Page>> {
        let mut held = self.lock();
        let loads = loads_of(&mut held, id, position);
        if view.is_empty() {
            return Arc::clone(&loads.unnamed);
        }
        match loads.named.iter().find(|(name, _)| name == view) {
            Some((_, page)) => Arc::clone(page),
            None => loads.add(view, Page::default()),
        }
    }

    /// Begins the session of the page load `view`, or anew the one of the pages
    /// that give no name, for a page that was just served.
    pub fn begin(&self, id: &str, position: usize, view: &str, page: Page) {
        let mut held = self.lock();
        let loads = loads_of(&mut held, id, position);
        if view.is_empty() {
            loads.unnamed = Arc::new(Mutex::new(page));
        } else {
            loads.add(view, page);
        }
    }

    /// How many documents of the review `id` have a session.
    pub fn count(&self, id: &str) -> usize {
        self.lock().iter().filter(|loads| loads.review == id).count()
    }

    /// Drops the sessions of the reviews that `is_open` does not name.
    pub fn retain(&self, is_open: impl Fn(&str) -> bool) {
        self.lock().retain(|loads| is_open(&loads.review));
    }

    /// Drops the sessions of the reviews that a change of the files `names` of
    /// the folder `review` ended: closed, or their request gone.
    pub fn take_changes(&self, review: &Path, names: &[String]) {
        let is_over = |id: &str| {
            let (closed, request) = (format!("{id}.closed"), format!("{id}.request.json"));
            let is_named = |name: &String| name.is_empty() || *name == closed || *name == request;
            names.iter().any(is_named) && {
                fault::tick();
                let is_there = |name: String| review.join(name).try_exists();
                matches!(is_there(closed), Ok(true)) || matches!(is_there(request), Ok(false))
            }
        };
        let ids: HashSet<String> = self.lock().iter().map(|loads| loads.review.clone()).collect();
        let over: HashSet<String> = ids.into_iter().filter(|id| is_over(id)).collect();
        if !over.is_empty() {
            self.retain(|id| !over.contains(id));
        }
    }
}

/// The session `page` once no other thread holds it, None when one still does
/// after `limit`.
pub fn hold_within(page: &Mutex<Page>, limit: Duration) -> Option<MutexGuard<'_, Page>> {
    let until = Instant::now() + limit;
    loop {
        match page.try_lock() {
            Ok(held) => return Some(held),
            Err(TryLockError::Poisoned(held)) => return Some(held.into_inner()),
            Err(TryLockError::WouldBlock) if Instant::now() >= until => return None,
            Err(TryLockError::WouldBlock) => fault::rest(REST),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pyvalue::loads;

    fn notes(text: &str) -> Vec<Value> {
        match loads(text) {
            Some(Value::List(ref mut items)) => std::mem::take(items),
            _ => panic!("{text} is no list"),
        }
    }

    fn ids(notes: &[Value]) -> Vec<&str> {
        notes.iter().map(|note| id_of(note).unwrap_or("none")).collect()
    }

    #[test]
    fn a_page_is_told_of_a_note_a_message_and_a_confidence_it_does_not_hold() {
        let served = r#"[{"id": "n1", "messages": [{"author": "h", "at": "1", "text": "a"}], "confidence": null}]"#;
        let mut known = Known::new();
        remember_notes(&mut known, &notes(served));
        let rows = [
            (served, false),
            // The author and the time make the message, not its text.
            (r#"[{"id": "n1", "messages": [{"text": "b", "at": "1", "author": "h"}]}]"#, false),
            (r#"[{"id": "n1", "messages": [{"author": "h", "at": "2", "text": "a"}]}]"#, true),
            (r#"[{"id": "n1", "messages": [{"author": "", "at": "1"}]}]"#, true),
            (r#"[{"id": "n1", "confidence": "high"}]"#, true),
            (r#"[{"id": "n1", "confidence": null, "confidence_at": "3"}]"#, true),
            (r#"[{"id": "n2"}]"#, true),
            (r#"[{"messages": []}]"#, true),
            (r#"["n2", 3]"#, false),
        ];
        for (text, is_more) in rows {
            assert_eq!(holds_more(&notes(text), &[&known, &Known::new()]), is_more, "{text}");
        }
        let mut sent = Known::new();
        remember_notes(&mut sent, &notes(rows[4].0));
        assert!(!holds_more(&notes(rows[4].0), &[&known, &sent]));
    }

    #[test]
    fn a_message_with_no_time_is_the_same_in_any_order_of_its_members() {
        let mut known = Known::new();
        remember_notes(&mut known, &notes(r#"[{"id": "n", "messages": [{"a": 1, "b": {"d": 1, "c": 2}}]}]"#));
        assert!(!holds_more(&notes(r#"[{"id": "n", "messages": [{"b": {"c": 2, "d": 1}, "a": 1}]}]"#), &[&known]));
    }

    #[test]
    fn a_page_sees_its_renamed_note_under_its_own_id_and_not_the_one_that_has_it() {
        let ids_of = [("n1", "n4")];
        let file = r#"[{"x": 1, "id": "n1"}, {"id": "n2"}, {"x": 2, "id": "n4", "y": 3}, "odd", {"x": 4}]"#;
        let shown = frame_notes(&ids_of, notes(file));
        assert_eq!(ids(&shown), ["n2", "n1", "none", "none"]);
        assert_eq!(dumps(&shown[1], Form::Line).as_deref(), Some(r#"{"x": 2, "id": "n1", "y": 3}"#));
        assert_eq!(frame_notes(&[], notes(file)).len(), 5);
    }

    #[test]
    fn a_tour_is_told_by_its_steps_and_its_plan() {
        let key = |text: &str| tour_key(loads(text).as_ref());
        assert_eq!(key("{}"), tour_key(None));
        assert_eq!(key(r#"{"tour": [], "tour_plan": [-1]}"#), key(r#"{"tour": "no", "tour_plan": [0.5]}"#));
        assert_eq!(key(r#"{"tour": [{"a": 1, "b": 2}]}"#), key(r#"{"tour": [{"b": 2, "a": 1}]}"#));
        assert_ne!(key(r#"{"tour": [1]}"#), key(r#"{"tour": [1], "tour_plan": [0]}"#));
        assert_eq!(tour_plan(&loads(r#"{"tour_plan": [0, 2]}"#).unwrap()), [0, 2]);
        assert!(tour_plan(&loads(r#"{"tour_plan": [0, true]}"#).unwrap()).is_empty());
    }

    #[test]
    fn a_page_begins_with_what_its_notes_file_says() {
        let text = r#"{"notes": [{"id": "n1", "proposal": {"card_id": "c", "at": "1"}}, {"id": "n2", "proposal": {}}],
                       "status": {"state": "done"}, "tour": [1]}"#;
        let body = loads(text);
        let page = Page::new(Some(text), body.as_ref());
        assert_eq!(page.text, Some(mark(text)));
        assert_eq!(page.status, mark(r#"{"state": "done"}"#));
        assert_eq!(page.base["n2"], r#"{"id": "n2", "proposal": {}}"#);
        assert_eq!(page.proposals.iter().map(|move_| (&*move_.note, &*move_.card)).collect::<Vec<_>>(), [("n1", "c")]);
        assert_ne!(page.tour, tour_key(None));
        assert_eq!(Page::new(None, None).status, mark("null"));
    }

    #[test]
    fn a_session_lasts_until_its_review_is_closed_or_gone() {
        let folder = std::env::temp_dir().join(format!("compass-session-{}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        for name in ["a.request.json", "b.request.json", "b.closed", "ab.request.json"] {
            std::fs::write(folder.join(name), "{}").unwrap();
        }
        let sessions = Sessions::default();
        for id in ["a", "ab", "b", "c"] {
            sessions.get(id, 0, "");
        }
        let open = || ["a", "ab", "b", "c"].map(|id| sessions.count(id));
        sessions.take_changes(&folder, &["a.notes.0.json".to_string(), "a.request.json".to_string()]);
        assert_eq!(open(), [1, 1, 1, 1]);
        sessions.take_changes(&folder, &["b.closed".to_string()]);
        assert_eq!(open(), [1, 1, 0, 1]);
        sessions.take_changes(&folder, &[String::new()]);
        assert_eq!(open(), [1, 1, 0, 0]);
        std::fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn a_session_that_stays_held_is_given_up() {
        let page = Mutex::new(Page::new(None, None));
        let held = hold_within(&page, Duration::ZERO);
        assert!(held.is_some() && hold_within(&page, Duration::from_millis(20)).is_none());
        drop(held);
        assert!(hold_within(&page, Duration::ZERO).is_some());
    }

    #[test]
    fn each_load_of_a_page_has_a_session_of_its_own_and_the_newest_are_kept() {
        let sessions = Sessions::default();
        let set = |view: &str, rev| sessions.get("r", 1, view).lock().unwrap().notes_rev = Some(rev);
        let get = |view: &str| sessions.get("r", 1, view).lock().unwrap().notes_rev;
        set("", 1);
        for number in 0..VIEWS_HELD as u64 {
            set(&format!("load{number}"), number);
        }
        assert_eq!((get("load0"), get("load15"), get("")), (Some(0), Some(15), Some(1)));
        assert_eq!(sessions.count("r"), 1);
        set("one more", 7);
        assert_eq!((get("load1"), get("one more"), get("")), (Some(1), Some(7), Some(1)));
        assert_eq!(get("load0"), None, "the oldest went");
        sessions.begin("r", 1, "", Page::default());
        assert_eq!((get(""), get("one more")), (None, Some(7)));
    }
}
