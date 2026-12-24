//! The state of the reviews of a vault, read from the files of
//! `.compass/tmp/review/`: which wait on the human, by the rules of
//! `list_waiting_reviews` and `waits_on_human` in Compass's `reviewlib.py`, and
//! which are not over and when age ends them, by `has_ended` there and
//! `ReviewIndex.ends` in `reviewindex.py`. `Project::read_rows` gives what the
//! main page shows of them.
//!
//! `Reader` holds the rules that read one listing of the folder. The parts of
//! one review are in `review`, and what Compass does with it in `status`.
//!
//! Files are read as Python reads them, by the modules `pyvalue`, `pytext` and
//! `pypath`.

use std::borrow::Cow;
use std::cell::OnceCell;
use std::cmp::Ordering;
use std::collections::HashMap;
use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};
use std::{fs, io};

use crate::fault;
use crate::locks::{REST, TRIES, is_held};
use crate::order;
use crate::pypath::{self, Resolver, plain};
use crate::pytext::{parse_iso, read_number};
use crate::pyvalue::{self, Value, codes, from_os, to_os};
use crate::review::list_answer_ids;
use crate::status::Turns;

/// How long an answered review takes revisions after its newest answer.
pub const REVISE_SECONDS: f64 = 24.0 * 3600.0;
const STAMP: usize = 15;
/// A time younger than this may stay the same at the next change: a file
/// system counts time in steps, of up to 2 s.
const STEP: f64 = 2.0;
pub const REQUEST: &str = ".request.json";
/// How much later than its file's time the time an answer names can be, as
/// where two clocks differ.
const CLOCK_SLACK: f64 = 60.0;

fn now_seconds() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64())
}

/// The time and size of a file or folder.
#[derive(Clone, Copy, PartialEq)]
pub struct Meta {
    mtime_ns: i128,
    size: u64,
}

impl Meta {
    fn of(metadata: &fs::Metadata) -> Self {
        let mtime_ns = metadata.modified().map_or(0, |at| match at.duration_since(UNIX_EPOCH) {
            Ok(after) => after.as_nanos() as i128,
            Err(before) => -(before.duration().as_nanos() as i128),
        });
        Self { mtime_ns, size: metadata.len() }
    }

    /// Of what `path` names, None when nothing opens there.
    pub fn look(path: &Path) -> Option<Self> {
        fault::tick();
        fs::metadata(path).ok().map(|metadata| Self::of(&metadata))
    }

    /// The time, in seconds since the epoch.
    pub fn seconds(self) -> f64 {
        self.mtime_ns as f64 / 1e9
    }

    /// Whether every later change gives it another time.
    pub fn is_settled(self) -> bool {
        (now_seconds() - self.seconds()).abs() > STEP
    }

    /// Whether the file is no older than `other`.
    pub fn follows(self, other: Self) -> bool {
        self.mtime_ns >= other.mtime_ns
    }
}

/// The form of a name by which the file system finds a file: Windows and macOS
/// take no notice of case.
fn fold(name: &str) -> Cow<'_, str> {
    if !cfg!(any(windows, target_os = "macos")) {
        return Cow::Borrowed(name);
    }
    let lower = |c: char| {
        let mut mapped = c.to_lowercase();
        match (mapped.next(), mapped.next()) {
            (Some(one), None) => one,
            _ => c,
        }
    };
    Cow::Owned(name.chars().map(lower).collect())
}

pub struct Entry {
    fold: String,
    pub name: String,
    /// None for a link that names nothing: a listing holds it, and no path
    /// opens it.
    meta: Option<Meta>,
}

/// The review folder as one listing: each name with its size and time, in the
/// order of the folded names.
#[derive(Default)]
pub struct Listing(Vec<Entry>);

impl Listing {
    /// The listing of `folder`, empty when it cannot be listed.
    fn read(folder: &Path) -> Self {
        fault::tick();
        let mut entries: Vec<Entry> = fs::read_dir(folder)
            .into_iter()
            .flatten()
            .filter_map(Result::ok)
            .filter_map(|entry| {
                fault::tick();
                let name = from_os(&entry.file_name());
                // A link has the size and time of the file it names, as `stat` gives them.
                let linked = entry.file_type().is_ok_and(|kind| kind.is_symlink());
                let metadata = if linked { fs::metadata(entry.path()) } else { entry.metadata() };
                Some(Entry { fold: fold(&name).into_owned(), meta: metadata.ok().map(|m| Meta::of(&m)), name })
            })
            .collect();
        order::sort_by(&mut entries, |a, b| (&a.fold, &a.name).cmp(&(&b.fold, &b.name)));
        Self(entries)
    }

    /// The names of the request files.
    pub fn requests(&self) -> impl DoubleEndedIterator<Item = &str> {
        self.0.iter().map(|entry| entry.name.as_str()).filter(|name| name.ends_with(REQUEST))
    }

    /// The entries from the first whose folded name is `fold` or after it.
    fn tail_from(&self, fold: &str) -> &[Entry] {
        &self.0[self.0.partition_point(|e| e.fold.as_str() < fold)..]
    }

    /// The size and time of the file that the path of `name` opens.
    pub fn get(&self, name: &str) -> Option<Meta> {
        let fold = fold(name);
        let mut found = None;
        for entry in self.tail_from(&fold).iter().take_while(|e| e.fold == fold) {
            if entry.name == name {
                return entry.meta;
            }
            found = found.or(entry.meta);
        }
        found
    }

    pub fn has(&self, name: &str) -> bool {
        self.get(name).is_some()
    }

    /// Whether the listing holds `name` itself or a path of that name opens.
    fn lists_or_has(&self, name: &str) -> bool {
        let fold = fold(name);
        self.tail_from(&fold).iter().take_while(|e| e.fold == fold).any(|e| e.name == name || e.meta.is_some())
    }

    /// The entries whose names start with `prefix`, its case included.
    fn entries<'a>(&'a self, prefix: &'a str) -> impl Iterator<Item = &'a Entry> {
        let folded = fold(prefix).into_owned();
        self.tail_from(&folded)
            .iter()
            .take_while(move |e| e.fold.starts_with(&folded))
            .filter(move |e| e.name.starts_with(prefix))
    }

    /// The names that start with `prefix`, its case included.
    pub fn starting<'a>(&'a self, prefix: &'a str) -> impl Iterator<Item = &'a str> {
        self.entries(prefix).map(|e| e.name.as_str())
    }

    /// `(n, name)` of each `<prefix><n>.json`, by `n`.
    pub fn numbered(&self, prefix: &str) -> Vec<((usize, String), String)> {
        let mut found: Vec<_> = self
            .starting(prefix)
            .filter_map(|name| Some((read_number(name[prefix.len()..].strip_suffix(".json")?)?, name.to_string())))
            .collect();
        order::sort_by(&mut found, |a, b| a.0.cmp(&b.0));
        found
    }
}

/// The name of the request file `name` without `.request.json`.
pub fn stem_of(name: &str) -> &str {
    name.strip_suffix(REQUEST).unwrap_or(name)
}

/// The name of the file `suffix` of the review whose request file is `request`.
pub fn beside(request: &str, suffix: &str) -> String {
    request.replace(REQUEST, suffix)
}

#[derive(Clone, Copy)]
pub enum Surface {
    Web,
    Obsidian,
    VsCode,
}

pub struct Request {
    pub id: Option<Value>,
    title: Option<String>,
    /// The documents it lists, as it writes them.
    pub files: Vec<String>,
    /// The Claude Code session that asked for the review, empty when it names
    /// none.
    pub session: String,
    pub surface: Option<Surface>,
    /// Whether it is a page to read, with nothing to answer.
    pub read_only: bool,
    pub revisable: bool,
    /// The comparison key of each listed document, held for a surface whose
    /// keys depend on the request and the vault alone.
    keys: OnceLock<Vec<Option<OsString>>>,
}

impl Request {
    fn parse(mut body: Value) -> Self {
        let id = body.take("id");
        let text = |value: Option<&Value>| value.and_then(Value::as_str).map(str::to_string);
        let mut files: Vec<String> = body
            .get("files")
            .and_then(Value::as_list)
            .into_iter()
            .flatten()
            .filter_map(|entry| text(entry.get("file")))
            .collect();
        if files.is_empty() {
            files.extend(text(body.get("file")));
        }
        let surface = match body.get("surface").and_then(Value::as_str) {
            Some("web") => Some(Surface::Web),
            Some("obsidian") => Some(Surface::Obsidian),
            Some("vscode" | "cursor") => Some(Surface::VsCode),
            _ => None,
        };
        let flag = |key: &str| matches!(body.get(key), Some(Value::Bool(true)));
        let read_only = flag("read_only");
        Self {
            id,
            title: text(body.get("title")),
            files,
            session: text(body.get("session")).unwrap_or_default(),
            surface,
            read_only,
            revisable: flag("revisable") || read_only,
            keys: OnceLock::new(),
        }
    }

    pub fn is_page(&self, position: usize) -> bool {
        self.files[position].to_lowercase().ends_with(".html")
    }

    /// The positions answered together with `position`: its own, and those of
    /// the page or record of the same folder and name.
    pub fn unit_positions(&self, position: usize) -> Vec<usize> {
        let (stem, extension) = split_extension(&self.files[position]);
        let partner = match extension.to_lowercase().as_str() {
            ".md" => ".html",
            ".html" => ".md",
            _ => return vec![position],
        };
        (0..self.files.len())
            .filter(|&i| {
                i == position || {
                    let (other, other_extension) = split_extension(&self.files[i]);
                    other == stem && other_extension.to_lowercase() == partner
                }
            })
            .collect()
    }
}

/// `posixpath.splitext`.
fn split_extension(name: &str) -> (&str, &str) {
    let start = name.rfind('/').map_or(0, |i| i + 1);
    let base = &name[start..];
    match base.rfind('.') {
        Some(dot) if base[..dot].bytes().any(|b| b != b'.') => name.split_at(start + dot),
        _ => (name, ""),
    }
}

/// The parsed object at `path`, or None when absent or not a whole JSON object.
/// An error for a file that is there and cannot be read now.
pub fn read_object(path: &Path) -> io::Result<Option<Value>> {
    fault::tick();
    fault::inject::at_read(path);
    let bytes = match fs::read(path) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        read => read?,
    };
    let text = std::str::from_utf8(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes));
    Ok(text.ok().and_then(pyvalue::loads).filter(|value| matches!(value, Value::Dict(_))))
}

/// Whether `name` is `<id>.notes.<i>.json`.
fn is_notes_file(name: &str) -> bool {
    let numbered = name.strip_suffix(".json").and_then(|name| name.rsplit_once(".notes."));
    numbered.is_some_and(|(_, number)| read_number(number).is_some())
}

/// Whether `body` is what a notes file holds, an object with a `notes` list.
pub fn holds_notes(body: &Value) -> bool {
    body.get("notes").and_then(Value::as_list).is_some()
}

#[derive(Default)]
struct Cache {
    requests: HashMap<String, (Meta, Arc<Request>)>,
    objects: HashMap<String, (Meta, Arc<Value>)>,
    pages: HashMap<PathBuf, (Meta, Arc<Vec<String>>)>,
}

/// The reviews that are not over, as `(id, ends)`, and the latest end of a
/// review that age ended, None when age ended none.
pub type OpenReviews = (Vec<(String, Option<f64>)>, Option<f64>);

/// Where the files of one review say it stands.
pub enum Standing {
    /// Not over; the time age ends it, None when it does not.
    Open(Option<f64>),
    /// Ended by age, at this time.
    Aged(f64),
    /// Ended otherwise.
    Over,
}

/// Why the page of a review is not to be opened.
pub enum NoPage {
    /// No request file names the review.
    Unknown,
    /// The review is over.
    Over,
    /// The place of the document in the request is not written as a number.
    NotANumber,
    /// The review lists no page at that place.
    NotListed,
}

/// A review that waits on the human.
pub struct Waiting {
    pub id: Arc<str>,
    /// Its title, or the name of its first document.
    pub title: String,
    /// The time of its request file.
    pub sent: i128,
}

/// The reviews that wait on the human, and what changes them.
pub struct WaitingReviews {
    /// Newest request first.
    pub reviews: Vec<Waiting>,
    /// The pages whose questions were looked for.
    pub pages: Files,
    /// When time alone takes a review off the list, in seconds since the epoch.
    pub until: f64,
    /// Whether every file asked for could be read.
    pub is_whole: bool,
}

/// One review as the main page lists it.
pub struct Row {
    pub id: String,
    /// Its title, or the name of its first document.
    pub title: String,
    /// When its request was written, or for a review that is over when it was
    /// last answered, in seconds since the epoch.
    pub at: f64,
}

/// The word a document is answered with.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Verdict {
    Approved,
    Changes,
}

impl Verdict {
    fn read(value: &Value) -> Option<Self> {
        match value.as_str()? {
            "approved" => Some(Self::Approved),
            "changes" => Some(Self::Changes),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Approved => "approved",
            Self::Changes => "changes",
        }
    }
}

/// An answer or revision file that counts.
pub struct Answer {
    /// Its name; a part answer is named by its number.
    pub file: String,
    /// The positions of the documents it answers, None for every one.
    pub positions: Option<Vec<usize>>,
}

/// What the human answered in one review.
pub struct Answers {
    /// The whole answer, the part answers by number, and the revisions by
    /// position and number.
    pub files: Vec<Answer>,
    /// The verdict of each document as it stands, None for one with no answer.
    pub verdicts: Vec<Option<Verdict>>,
}

/// A send of notes to Compass.
pub struct Sent {
    pub number: i64,
    pub file: String,
    /// The position it names, None for a number that is none.
    pub position: Option<usize>,
}

/// The order of the reviews that are over: the newest answer first.
fn newest_first(a: &Row, b: &Row) -> Ordering {
    let ids = || codes(&b.id).cmp(codes(&a.id));
    b.at.total_cmp(&a.at).then_with(ids).then_with(|| codes(&b.title).cmp(codes(&a.title)))
}

/// Files, each with its time and size from before it was read, None for one
/// that was not there.
pub type Files = Vec<(PathBuf, Option<Meta>)>;

/// What the main page shows of the reviews of one vault.
pub struct Rows {
    /// The reviews that wait on the human, newest request first.
    pub waiting: Vec<Row>,
    /// The newest answered of the reviews that are over, newest answer first.
    pub ended: Vec<Row>,
    /// How many reviews have every document answered, are not over and do not
    /// wait.
    pub answered: usize,
    /// The files that can change these rows with no name added to the review
    /// folder or taken from it.
    pub files: Files,
    /// When time alone changes these rows, in seconds since the epoch.
    pub until: f64,
}

impl Default for Rows {
    fn default() -> Self {
        Self { waiting: Vec::new(), ended: Vec::new(), answered: 0, files: Files::new(), until: f64::INFINITY }
    }
}

/// One project: its vault and what has been parsed from it.
pub struct Project {
    root: PathBuf,
    vault: PathBuf,
    review: PathBuf,
    cache: Cache,
    /// The time that stands for the clock, where one is set.
    time: Option<f64>,
}

impl Project {
    /// The project whose `.compass` folder is `vault`, which may not exist.
    pub fn open(vault: &Path) -> Self {
        fault::tick();
        let vault = fs::canonicalize(vault).map(plain).unwrap_or_else(|_| vault.to_path_buf());
        let root = vault.parent().map(Path::to_path_buf).unwrap_or_else(|| vault.clone());
        let review = vault.join("tmp").join("review");
        Self { root, vault, review, cache: Cache::default(), time: None }
    }

    /// The project, for whose rules it is always `time`, in seconds since the
    /// epoch.
    pub fn at(self, time: f64) -> Self {
        Self { time: Some(time), ..self }
    }

    /// The time by which the reviews are judged, in seconds since the epoch.
    pub fn now(&self) -> f64 {
        self.time.unwrap_or_else(now_seconds)
    }

    /// The review folder as it is now, for `read`.
    pub fn list_folder(&self) -> Listing {
        Listing::read(&self.review)
    }

    /// A reading of the reviews in `listing`, which takes the folder as one
    /// state and reads a file of it once.
    pub fn read<'a>(&'a mut self, listing: &'a Listing) -> Reader<'a> {
        Reader {
            now: self.now(),
            root: &self.root,
            vault: &self.vault,
            review: &self.review,
            cache: &mut self.cache,
            listing,
            obsidian: OnceCell::new(),
            resolver: Resolver::default(),
            any_case: false,
            later: None,
            opened: None,
            turns: Turns::default(),
            is_whole: true,
            is_deciding: false,
            unread: None,
            waited: None,
        }
    }

    /// Has the files `names` of the review folder read again even where their
    /// time and size stay the same.
    pub fn forget<'n>(&mut self, names: impl Iterator<Item = &'n str>) {
        for name in names {
            self.cache.objects.remove(name);
            if let Some((meta, _)) = self.cache.requests.get_mut(name) {
                meta.size = u64::MAX;
            }
        }
    }

    /// The reviews that wait on the human. With `by_name`, only those whose id
    /// is the name of their request file, the way `ReviewIndex` files them.
    pub fn read_waiting(&mut self, by_name: bool) -> WaitingReviews {
        let listing = self.list_folder();
        let mut reader = self.read(&listing);
        let (mut reviews, mut pages, mut until) = (Vec::new(), Files::new(), f64::INFINITY);
        for Entry { name, meta, .. } in &listing.0 {
            // `list_waiting_reviews` passes over a review whose `.closed` it lists.
            let (Some(stem), Some(meta)) = (name.strip_suffix(REQUEST), meta) else {
                continue;
            };
            if listing.lists_or_has(&beside(name, ".closed")) {
                continue;
            }
            let Some(request) = reader.request(name) else {
                continue;
            };
            let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                continue;
            };
            if by_name && (id != stem || !is_filed(stem)) {
                continue;
            }
            reader.opened = Some(Files::new());
            let waits = reader.is_waiting(name, &request);
            pages.extend(reader.take_opened().into_iter().filter(|(path, _)| path.parent() != Some(reader.review)));
            reader.opened = None;
            if waits {
                until = reader.find_end(name, &request).map_or(until, |end| end.min(until));
                reviews.push(Waiting { sent: meta.mtime_ns, id: id.into(), title: read_title(&request, id) });
            }
        }
        sort_waiting(&mut reviews);
        let is_whole = reader.is_whole;
        reader.forget_removed();
        WaitingReviews { reviews, pages, until, is_whole }
    }

    /// The review folder.
    pub fn review_folder(&self) -> &Path {
        &self.review
    }

    /// What the main page shows of the reviews, those over with an answer at
    /// most `window` seconds old, and of these the `most` newest. A page to read
    /// is not among them. An answer is not written before the time it names, so
    /// the times of the answer files, which the listing gives, say which of the
    /// reviews that are over have to be opened.
    pub fn read_rows(&mut self, window: f64, most: usize) -> Rows {
        let mut rows = Rows::default();
        let listing = self.list_folder();
        let mut reader = self.read(&listing);
        reader.opened = Some(Files::new());
        let now = reader.now;
        let mut waiting = Vec::new();
        let mut over: Vec<(f64, &str)> = Vec::new();
        for Entry { name, meta, .. } in &listing.0 {
            let (Some(stem), Some(meta)) = (name.strip_suffix(REQUEST), meta) else {
                continue;
            };
            if !listing.lists_or_has(&beside(name, ".closed")) {
                let Some(request) = reader.request(name) else {
                    // One that is still being written.
                    rows.files.push((reader.review.join(to_os(name)), Some(*meta)));
                    continue;
                };
                let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                    continue;
                };
                if request.read_only {
                    continue;
                }
                let waits = reader.is_waiting(name, &request);
                if waits || matches!(reader.standing(name, stem), Standing::Open(_)) {
                    if waits {
                        waiting.push(Waiting { sent: meta.mtime_ns, id: id.into(), title: read_title(&request, id) });
                    } else {
                        rows.answered += 1;
                    }
                    rows.until = reader.find_end(name, &request).map_or(rows.until, |end| end.min(rows.until));
                    rows.files.extend(reader.take_opened());
                    continue;
                }
            }
            if let Some(written) = reader.last_answer_file(name).filter(|at| at + CLOCK_SLACK >= now - window) {
                over.push((written, name));
            }
            reader.take_opened();
        }
        sort_waiting(&mut waiting);
        let row = |held: Waiting| Row { id: held.id.to_string(), title: held.title, at: held.sent as f64 / 1e9 };
        rows.waiting = waiting.into_iter().map(row).collect();
        order::sort_by(&mut over, |a, b| b.0.total_cmp(&a.0));
        let mut ended: Vec<(Row, Files)> = Vec::new();
        for (written, name) in over {
            if ended.len() >= most && ended.last().is_some_and(|(last, _)| last.at > written + CLOCK_SLACK) {
                break;
            }
            let Some(request) = reader.request(name).filter(|request| !request.read_only) else {
                continue;
            };
            let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                continue;
            };
            let answers = reader.read_answers(name, &request);
            let at = reader.find_last_written(&answers.files);
            let opened = reader.take_opened();
            if at.is_none() {
                // An answer that is still being written.
                rows.files.extend(opened);
                continue;
            }
            if let Some(at) = at.filter(|at| now - at <= window) {
                let row = Row { id: id.to_string(), title: read_title(&request, id), at };
                let place = ended.partition_point(|(held, _)| newest_first(held, &row).is_lt());
                ended.insert(place, (row, opened));
                ended.truncate(most);
            }
        }
        for (row, opened) in ended {
            rows.until = rows.until.min(row.at + window);
            rows.files.extend(opened);
            rows.ended.push(row);
        }
        if !reader.is_whole {
            // The folder is there, so these rows are read again at the next look.
            rows.files.push((reader.review.to_path_buf(), None));
        }
        reader.forget_removed();
        rows
    }

    /// The request file of the review `id`, a name of letters, digits, `_` and
    /// `-`, and the surface it names, empty when it names none; None when no
    /// request file is of that review.
    pub fn find_request(&self, id: &str) -> Option<(PathBuf, String)> {
        let path = self.review.join(format!("{id}{REQUEST}"));
        let body = read_object(&path).ok()??;
        let surface = body.get("surface").and_then(Value::as_str).unwrap_or_default().to_string();
        (body.get("id").and_then(Value::as_str) == Some(id)).then_some((path, surface))
    }

    /// The waiting list as JSON: `[{"id", "title"}]`.
    pub fn format_waiting(&mut self) -> String {
        format_list(&self.read_waiting(false).reviews, |out, Waiting { id, title, .. }| {
            out.push_str("{\"id\":");
            pyvalue::write_string(out, id);
            out.push_str(",\"title\":");
            pyvalue::write_string(out, title);
            out.push('}');
        })
    }

    /// `(id, ends)` of each request file whose review is not over: `id` is the
    /// file's name without `.request.json`, and `ends` the time age ends the
    /// review, None when it does not. A request that cannot be read yet is not
    /// over. With them, the latest end of a review that age ended. Times are in
    /// seconds since the epoch.
    pub fn list_open(&mut self) -> OpenReviews {
        let listing = self.list_folder();
        let mut reader = self.read(&listing);
        reader.any_case = cfg!(windows);
        let mut found = Vec::new();
        let mut last_aged: Option<f64> = None;
        for Entry { name, .. } in &listing.0 {
            let Some(stem) = name.strip_suffix(REQUEST) else {
                continue;
            };
            match reader.standing(name, stem) {
                Standing::Open(ends) => found.push((stem.to_string(), ends)),
                Standing::Aged(at) => last_aged = Some(last_aged.map_or(at, |last| last.max(at))),
                Standing::Over => {}
            }
        }
        reader.forget_removed();
        (found, last_aged)
    }

    /// The folder of the page at `position` of the review `id`, a review that is
    /// not over; None when the request names no surface that places its
    /// documents.
    pub fn open_page(&mut self, id: &str, position: &str) -> Result<Option<PathBuf>, NoPage> {
        let listing = self.list_folder();
        let mut reader = self.read(&listing);
        reader.any_case = cfg!(windows);
        let (name, request) = reader.find(id).ok_or(NoPage::Unknown)?;
        if reader.has_ended(&name) {
            return Err(NoPage::Over);
        }
        if !(1..=6).contains(&position.len()) || !position.bytes().all(|byte| byte.is_ascii_digit()) {
            return Err(NoPage::NotANumber);
        }
        let position: usize = position.parse().map_err(|_| NoPage::NotANumber)?;
        if position >= request.files.len() || !request.is_page(position) {
            return Err(NoPage::NotListed);
        }
        Ok(reader.locate(&request, position).and_then(|path| path.parent().map(Path::to_path_buf)))
    }

    /// The reviews that are not over as JSON: `[{"id", "ends"}]`.
    pub fn format_open(&mut self) -> String {
        format_list(&self.list_open().0, |out, (id, ends)| {
            out.push_str("{\"id\":");
            pyvalue::write_string(out, id);
            out.push_str(",\"ends\":");
            out.push_str(&ends.map_or_else(|| "null".to_string(), |at| at.to_string()));
            out.push('}');
        })
    }
}

/// Whether `ReviewIndex` knows the review of the request file
/// `<stem>.request.json`: it files a review under its name up to the first dot,
/// and `serve` is the service's own.
pub fn is_filed(stem: &str) -> bool {
    !stem.is_empty() && stem != "serve" && !stem.contains('.')
}

/// Sorts the waiting reviews, the newest request first.
fn sort_waiting(found: &mut [Waiting]) {
    order::sort_by(found, compare_waiting);
}

/// The order of two waiting reviews, the newest request first.
pub fn compare_waiting(a: &Waiting, b: &Waiting) -> Ordering {
    let ids = || codes(&b.id).cmp(codes(&a.id));
    b.sent.cmp(&a.sent).then_with(ids).then_with(|| codes(&b.title).cmp(codes(&a.title)))
}

/// `items` as a JSON array, each written by `write`.
pub fn format_list<T>(items: &[T], write: impl Fn(&mut String, &T)) -> String {
    let mut out = String::from("[");
    for (at, item) in items.iter().enumerate() {
        if at > 0 {
            out.push(',');
        }
        write(&mut out, item);
    }
    out.push(']');
    out
}

/// One reading of a project against one listing of its review folder.
pub struct Reader<'a> {
    root: &'a Path,
    vault: &'a Path,
    pub review: &'a Path,
    cache: &'a mut Cache,
    pub listing: &'a Listing,
    pub now: f64,
    obsidian: OnceCell<Option<PathBuf>>,
    pub resolver: Resolver,
    /// Whether a later request's file may end in any case on Windows, as the
    /// glob of `has_ended` finds it; `list_waiting_reviews` searches a listing
    /// by the exact name.
    any_case: bool,
    /// The requests after a stamp, by the documents they list, with that stamp.
    later: Option<(Vec<u32>, HashMap<OsString, Later>)>,
    /// The answers, notes and pages looked at, where they are asked for.
    opened: Option<Files>,
    /// The sessions that own the reviews, with their last turns.
    pub turns: Turns,
    /// Whether every file asked for could be read.
    pub is_whole: bool,
    /// Whether what is read is for a decision: a file that is held, or a notes
    /// file that is not whole, is then read again for a second.
    is_deciding: bool,
    /// Why a file could not be read for the decision, None while each could.
    pub unread: Option<String>,
    /// Why the decision waited for a file, None while it did not. The folder may
    /// hold other files by then than the listing says.
    pub waited: Option<String>,
}

/// The newest stamps of the requests that list one document.
#[derive(Default)]
struct Later {
    /// Of a request that asks for an answer.
    asking: Option<Vec<u32>>,
    /// Of any request, a page to read included.
    any: Vec<u32>,
}

impl<'a> Reader<'a> {
    /// The files looked at since the last call of this.
    fn take_opened(&mut self) -> Files {
        self.opened.as_mut().map(std::mem::take).unwrap_or_default()
    }

    /// What `read` finds in the file `name`, None for one that is not there or not
    /// whole. For a decision it is asked again for a second while the file is held
    /// or, with `is_needed`, while it finds nothing; `unread` then says so.
    pub fn read_settled<T>(
        &mut self,
        name: &str,
        is_needed: bool,
        read: &dyn Fn() -> io::Result<Option<T>>,
    ) -> io::Result<Option<T>> {
        // One such file is enough to decide nothing.
        let mut left = if self.is_deciding && self.unread.is_none() { TRIES } else { 1 };
        loop {
            let found = read();
            let why = match &found {
                Err(_) | Ok(None) if is_needed => "is absent or not yet whole",
                Err(error) if is_held(error) => "is held open by another process",
                _ => return found,
            };
            if self.is_deciding {
                self.waited.get_or_insert_with(|| format!("{name} {why}"));
            }
            left -= 1;
            if left == 0 {
                if self.is_deciding {
                    self.unread.get_or_insert_with(|| format!("{name} {why}"));
                }
                return found;
            }
            fault::rest(REST);
        }
    }

    /// Reads for a decision from here on, or no longer. The newer requests are
    /// looked for again: one that was held is not in the index.
    pub fn decide(&mut self, is_deciding: bool) {
        self.is_deciding = is_deciding;
        self.later = None;
    }

    /// The request in the file `name`, None for one that is not there or is not a
    /// whole JSON object. While another process keeps the file from being read,
    /// it is the request as it was read before.
    pub fn request(&mut self, name: &str) -> Option<Arc<Request>> {
        let meta = self.listing.get(name)?;
        let held = self.cache.requests.get(name);
        if let Some((_, request)) = held.filter(|(held, _)| *held == meta) {
            return Some(Arc::clone(request));
        }
        let path = self.review.join(to_os(name));
        let Ok(body) = self.read_settled(name, false, &|| read_object(&path)) else {
            self.is_whole = false;
            return self.cache.requests.get(name).map(|(_, request)| Arc::clone(request));
        };
        let request = Arc::new(Request::parse(body?));
        self.cache.requests.insert(name.to_string(), (meta, Arc::clone(&request)));
        Some(request)
    }

    /// The JSON object in the file `name`, None for one that is not there or is
    /// not whole. A file that is kept from being read counts as it was read before.
    pub fn object(&mut self, name: &str) -> Option<Arc<Value>> {
        let meta = self.listing.get(name)?;
        if let Some(opened) = &mut self.opened {
            let path = self.review.join(to_os(name));
            if opened.iter().all(|(held, _)| *held != path) {
                opened.push((path, Some(meta)));
            }
        }
        let is_notes = self.is_deciding && is_notes_file(name);
        let held = self.cache.objects.get(name);
        if let Some((_, value)) = held.filter(|(held, value)| *held == meta && (!is_notes || holds_notes(value))) {
            return Some(Arc::clone(value));
        }
        let path = self.review.join(to_os(name));
        let read = || read_object(&path).map(|body| body.filter(|body| !is_notes || holds_notes(body)));
        let Ok(value) = self.read_settled(name, is_notes, &read) else {
            self.is_whole = false;
            return self.cache.objects.get(name).map(|(_, value)| Arc::clone(value));
        };
        let value = Arc::new(value?);
        self.cache.objects.insert(name.to_string(), (meta, Arc::clone(&value)));
        Some(value)
    }

    fn forget_removed(&mut self) {
        let listing = self.listing;
        self.cache.requests.retain(|name, _| listing.has(name));
        self.cache.objects.retain(|name, _| listing.has(name));
    }

    // Where a listed document is.

    fn obsidian_root(&self) -> Option<&Path> {
        self.obsidian
            .get_or_init(|| {
                fault::tick();
                self.vault.ancestors().find(|a| a.join(".obsidian").is_dir()).map(Path::to_path_buf)
            })
            .as_deref()
    }

    /// The path of the document `file` for a request naming `surface`; with no
    /// surface, the Markdown editors' answer comes before the browser's. The
    /// browser and VS Code place documents under a folder named `.compass`.
    pub fn resolve(&self, surface: Option<Surface>, file: &str) -> Option<PathBuf> {
        let named = self.vault.file_name().is_some_and(|name| name == ".compass");
        match surface {
            Some(Surface::Web) => named.then(|| pypath::join(self.vault, file)),
            Some(Surface::Obsidian) => self.obsidian_root().map(|root| pypath::join(root, file)),
            Some(Surface::VsCode) => named.then(|| pypath::join(self.root, file)),
            None => match self.obsidian_root() {
                Some(root) => Some(pypath::join(root, file)),
                None => named.then(|| pypath::join(self.root, file)),
            },
        }
    }

    /// The comparison key of each listed document, None for one with no place.
    pub fn keys<'r>(&mut self, request: &'r Request) -> Cow<'r, [Option<OsString>]> {
        if let Some(held) = request.keys.get() {
            return Cow::Borrowed(held);
        }
        let keys: Vec<Option<OsString>> = request
            .files
            .iter()
            .map(|file| self.resolve(request.surface, file).map(|path| self.resolver.key(&path)))
            .collect();
        // Whether a folder holds `.obsidian/` can change while the service runs.
        if matches!(request.surface, Some(Surface::Web | Surface::VsCode)) {
            Cow::Borrowed(request.keys.get_or_init(|| keys))
        } else {
            Cow::Owned(keys)
        }
    }

    // Answers.

    /// Whether `verdict` is a well-formed answer to `request`.
    fn valid_verdict(verdict: &Value, request: &Request) -> bool {
        let word = |v: &Value| Verdict::read(v).is_some();
        let list = |key: &str| verdict.get(key).is_none_or(|v| v.as_list().is_some());
        let mark = |entry: &Value| {
            entry.get("file").and_then(Value::as_str).is_some()
                && matches!(entry.get("read"), Some(Value::Bool(_)))
                && matches!(entry.get("note"), None | Some(Value::Null | Value::Str(_)))
                && entry.get("verdict").is_none_or(word)
        };
        request.id.as_ref().is_some_and(|id| verdict.get("id").unwrap_or(&Value::Null).equals(id))
            && verdict.get("verdict").is_some_and(word)
            && list("comments")
            && list("edited")
            && list("files")
            && verdict.get("files").and_then(Value::as_list).into_iter().flatten().all(mark)
    }

    /// The positions a well-formed partial answer covers, else None.
    fn covered(verdict: &Value, request: &Request) -> Option<Vec<usize>> {
        let entries = verdict.get("files")?.as_list()?;
        if entries.is_empty() || !Self::valid_verdict(verdict, request) {
            return None;
        }
        let mut seen = Vec::with_capacity(entries.len());
        for entry in entries {
            let index = entry.get("index")?.as_position()?;
            if index >= request.files.len() || seen.contains(&index) {
                return None;
            }
            seen.push(index);
        }
        Some(seen)
    }

    /// `(n, name, positions, answer)` of each valid `<id>.verdict.<n>.json`, by
    /// `n`.
    fn partials(&mut self, name: &str, request: &Request) -> Vec<(String, String, Vec<usize>, Arc<Value>)> {
        let found = self.listing.numbered(&beside(name, ".verdict."));
        found
            .into_iter()
            .filter_map(|((_, n), file)| {
                let answer = self.object(&file)?;
                let covered = Self::covered(&answer, request)?;
                Some((if n.is_empty() { "0".to_string() } else { n }, file, covered, answer))
            })
            .collect()
    }

    /// The answers of the review, read from its whole answer, its part answers
    /// and its revisions.
    pub fn read_answers(&mut self, name: &str, request: &Request) -> Answers {
        // The verdict of a document is that of its entry, else that of the answer.
        let word = |answer: &Value, at: usize| {
            let entry = answer.get("files").and_then(Value::as_list).and_then(|entries| entries.get(at));
            entry.and_then(|entry| entry.get("verdict")).or_else(|| answer.get("verdict")).and_then(Verdict::read)
        };
        let mut files = Vec::new();
        let mut verdicts = vec![None; request.files.len()];
        let whole = beside(name, ".verdict.json");
        if let Some(answer) = self.object(&whole).filter(|answer| Self::valid_verdict(answer, request)) {
            verdicts = (0..request.files.len()).map(|at| word(&answer, at)).collect();
            files.push(Answer { file: whole, positions: None });
        }
        for (n, file, covered, answer) in self.partials(name, request) {
            for (at, &position) in covered.iter().enumerate() {
                verdicts[position] = verdicts[position].or_else(|| word(&answer, at));
            }
            let listed = beside(name, &format!(".verdict.{n}.json"));
            let positions = if listed == file {
                covered
            } else {
                self.object(&listed).and_then(|answer| Self::covered(&answer, request)).unwrap_or_default()
            };
            files.push(Answer { file: listed, positions: Some(positions) });
        }
        for (position, file, answer) in self.revisions(name, request, &verdicts) {
            verdicts[position] = word(&answer, 0);
            files.push(Answer { file, positions: Some(vec![position]) });
        }
        Answers { files, verdicts }
    }

    /// `(i, name, revision)` of each valid `<id>.revision.<i>.<k>.json`, by `i`
    /// and `k`; `verdicts` holds a word for each answered document.
    fn revisions(
        &mut self,
        name: &str,
        request: &Request,
        verdicts: &[Option<Verdict>],
    ) -> Vec<(usize, String, Arc<Value>)> {
        let prefix = beside(name, ".revision.");
        let mut found = Vec::new();
        for file in self.listing.starting(&prefix) {
            let numbers = file[prefix.len()..].strip_suffix(".json").and_then(|numbers| numbers.split_once('.'));
            let Some((Some(index), Some(number))) = numbers.map(|(i, k)| (read_number(i), read_number(k))) else {
                continue;
            };
            let Some(position) = to_position(&index).filter(|&at| verdicts.get(at).is_some_and(Option::is_some)) else {
                continue;
            };
            // A revision is numbered from 1.
            if number.0 > 0
                && let Some(answer) = self.object(file)
                && Self::covered(&answer, request).is_some_and(|covered| covered == [position])
            {
                found.push((position, number, file, answer));
            }
        }
        order::sort_by(&mut found, |a, b| (a.0, &a.1).cmp(&(b.0, &b.1)));
        found.into_iter().map(|(position, _, file, answer)| (position, file.to_string(), answer)).collect()
    }

    /// When the file `name` was written: the time its `at` names, else that of
    /// the file.
    pub fn written_at(&mut self, name: &str) -> Option<f64> {
        let at = self.object(name).and_then(|v| v.get("at")?.as_str().and_then(parse_iso));
        at.or_else(|| self.listing.get(name).map(Meta::seconds))
    }

    /// The time of the newest of `answers`.
    pub fn find_last_written(&mut self, answers: &[Answer]) -> Option<f64> {
        answers.iter().filter_map(|answer| self.written_at(&answer.file)).reduce(f64::max)
    }

    /// The latest time of an answer or revision file of the review, by its name
    /// alone; None when it has none.
    fn last_answer_file(&self, name: &str) -> Option<f64> {
        let mut last: Option<f64> = None;
        for part in [".verdict.", ".revision."] {
            let prefix = beside(name, part);
            let files = self.listing.entries(&prefix).filter(|e| e.name.ends_with(".json"));
            last = files.filter_map(|e| e.meta).map(Meta::seconds).chain(last).reduce(f64::max);
        }
        last
    }

    /// The `.taken` marker of an answer, revision or send file.
    pub fn find_marker(&self, file: &str) -> Option<Meta> {
        self.listing.get(&format!("{}.taken", file.strip_suffix(".json").unwrap_or(file)))
    }

    /// Each whole `<id>.send.<n>.json`, by `n`.
    pub fn read_sends(&mut self, name: &str) -> Vec<Sent> {
        let found = self.listing.numbered(&beside(name, ".send."));
        found
            .into_iter()
            .filter_map(|((_, number), file)| {
                let body = self.object(&file)?;
                let index = body.get("index").filter(|index| index.is_int())?;
                let position = index.as_position();
                let number = if number.is_empty() { 0 } else { number.parse().unwrap_or(i64::MAX) };
                body.get("n")?.is_int().then_some(Sent { number, file, position })
            })
            .collect()
    }

    /// Whether nobody has taken one of `answers` or the newest send.
    pub fn holds_untaken(&mut self, name: &str, answers: &[Answer]) -> bool {
        self.read_sends(name).last().is_some_and(|send| self.find_marker(&send.file).is_none())
            || answers.iter().any(|answer| self.find_marker(&answer.file).is_none())
    }

    /// Whether the review is answered: it has a whole answer file, it is a page
    /// to read, or its part answers and moves cover its two or more documents.
    pub fn is_answered(&mut self, name: &str, request: &Request) -> bool {
        let count = request.files.len();
        if request.read_only || self.listing.has(&beside(name, ".verdict.json")) {
            return true;
        }
        if count <= 1 {
            return false;
        }
        let mut covered = self.moved(name, request);
        for position in self.partials(name, request).into_iter().flat_map(|part| part.2) {
            covered[position] = true;
        }
        !covered.contains(&false)
    }

    /// `(ends, aged)` of an answered, revisable review. Its window starts at its
    /// newest answer or revision, and for a page to read when its request was
    /// written. `aged` once the window has passed with every answer and send
    /// taken; `ends` is when it passes, None while one is untaken or when the
    /// window has no start.
    fn age(&mut self, name: &str, request: &Request) -> (Option<f64>, bool) {
        let answers = self.read_answers(name, request).files;
        let start = if request.read_only {
            self.listing.get(name).map(Meta::seconds)
        } else {
            self.find_last_written(&answers)
        };
        if self.holds_untaken(name, &answers) {
            return (None, false);
        }
        (start.map(|at| at + REVISE_SECONDS), start.is_some_and(|at| self.now - at >= REVISE_SECONDS))
    }

    /// When age ends the review, None when it does not.
    fn find_end(&mut self, name: &str, request: &Request) -> Option<f64> {
        if request.revisable && self.is_answered(name, request) { self.age(name, request).0 } else { None }
    }

    /// Whether `ReviewIndex` gives the open review `stem` its end time: it times
    /// a page to read and a review with an answer file.
    fn is_timed(&self, stem: &str, request: &Request) -> bool {
        let answer = |part: &str| self.listing.starting(&format!("{stem}{part}")).any(|file| file.ends_with(".json"));
        is_filed(stem) && (request.read_only || answer(".verdict.") || answer(".revision."))
    }

    /// For each position, whether a `.moved.<i>` marker says that a newer review
    /// took it over.
    pub fn moved(&self, name: &str, request: &Request) -> Vec<bool> {
        (0..request.files.len()).map(|i| self.listing.has(&beside(name, &format!(".moved.{i}")))).collect()
    }

    // Newer reviews of the same documents.

    /// The requests that a review with the stamp `stamp` has to be held against,
    /// by the documents they list. The index holds those after the lowest stamp
    /// asked for, so no older request is read for it.
    fn later_index(&mut self, stamp: &[u32]) -> &HashMap<OsString, Later> {
        if self.later.as_ref().is_none_or(|(floor, _)| floor.as_slice() > stamp) {
            let mut index: HashMap<OsString, Later> = HashMap::new();
            let listing = self.listing;
            let (any_case, folded) = (self.any_case, fold(REQUEST));
            let requests = listing
                .0
                .iter()
                .filter(|e| if any_case { e.fold.ends_with(folded.as_ref()) } else { e.name.ends_with(REQUEST) });
            for Entry { name, .. } in requests {
                let own = stamp_of(name);
                if own.as_slice() <= stamp {
                    continue;
                }
                let Some(request) = self.request(name) else {
                    continue;
                };
                for key in self.keys(&request).iter().flatten() {
                    let later = index.entry(key.clone()).or_default();
                    later.any = std::mem::take(&mut later.any).max(own.clone());
                    if !request.read_only {
                        later.asking = later.asking.take().max(Some(own.clone()));
                    }
                }
            }
            self.later = Some((stamp.to_vec(), index));
        }
        &self.later.get_or_insert_default().1
    }

    /// Whether a request with a later stamp lists one of the documents at
    /// `positions`. A page to read is later only for a page to read.
    pub fn listed_later(&mut self, name: &str, request: &Request, positions: &[usize]) -> bool {
        let keys = self.keys(request);
        let stamp = stamp_of(name);
        let later = self.later_index(&stamp);
        positions.iter().filter_map(|&i| keys[i].as_ref()).filter_map(|key| later.get(key)).any(|held| {
            let newest = if request.read_only { Some(&held.any) } else { held.asking.as_ref() };
            newest.is_some_and(|newest| *newest > stamp)
        })
    }

    /// For each position, whether a newer review holds it: moved there, or listed
    /// by a later request, itself or as the record or page paired with it.
    pub fn taken_over(&mut self, name: &str, request: &Request) -> Vec<bool> {
        let mut taken = self.moved(name, request);
        let all: Vec<usize> = (0..request.files.len()).collect();
        if self.listed_later(name, request, &all) {
            for i in all {
                taken[i] = taken[i] || self.listed_later(name, request, &request.unit_positions(i));
            }
        }
        taken
    }

    /// Whether later requests list the review's documents and newer reviews
    /// hold every one of them; a later listing of any of its documents replaces
    /// a page to read.
    pub fn is_replaced(&mut self, name: &str, request: &Request) -> bool {
        let all: Vec<usize> = (0..request.files.len()).collect();
        self.listed_later(name, request, &all)
            && (request.read_only || !self.taken_over(name, request).contains(&false))
    }

    /// Where the review of the request file `name`, whose name before
    /// `.request.json` is `stem`, stands.
    pub fn standing(&mut self, name: &str, stem: &str) -> Standing {
        // A request that no path opens is withdrawn.
        if !self.listing.has(name) || self.listing.has(&beside(name, ".closed")) {
            return Standing::Over;
        }
        let Some(request) = self.request(name) else {
            return Standing::Open(None);
        };
        if !self.is_answered(name, &request) {
            return Standing::Open(None);
        }
        if !request.revisable {
            return Standing::Over;
        }
        let (ends, aged) = self.age(name, &request);
        if self.is_replaced(name, &request) {
            return Standing::Over;
        }
        match ends {
            Some(at) if aged => Standing::Aged(at),
            _ => Standing::Open(ends.filter(|_| self.is_timed(stem, &request))),
        }
    }

    // The question itself.

    /// Whether `list_waiting_reviews` lists the review, which has no closed
    /// marker.
    fn is_waiting(&mut self, name: &str, request: &Request) -> bool {
        // With every document answered at once, only a page can still hold a question.
        let holds_page = || (0..request.files.len()).any(|i| request.is_page(i));
        (!self.listing.lists_or_has(&beside(name, ".verdict.json")) || holds_page())
            && self.waits_on_human(name, request)
    }

    /// Whether the review waits on the human: a document of it has no answer, or
    /// one that no newer review holds has an open question.
    pub fn waits_on_human(&mut self, name: &str, request: &Request) -> bool {
        if request.read_only || self.listing.has(&beside(name, ".closed")) {
            return false;
        }
        if !self.is_answered(name, request) {
            return true;
        }
        // Every document is answered.
        if !request.revisable || self.age(name, request).1 || self.is_replaced(name, request) {
            return false;
        }
        let taken_over = self.taken_over(name, request);
        let mut kept = (0..request.files.len()).filter(|&at| !taken_over[at]);
        self.is_located(request) && kept.any(|at| !self.find_open_answers(name, request, at).is_empty())
    }

    /// The ids of the answers of the page at `path`, in page order. A page that is
    /// kept from being read counts as it was read before.
    pub fn page_questions(&mut self, path: PathBuf) -> Option<Arc<Vec<String>>> {
        let meta = Meta::look(&path);
        if let Some(opened) = &mut self.opened {
            opened.push((path.clone(), meta));
        }
        let meta = meta?;
        let held = self.cache.pages.get(&path);
        if let Some((_, ids)) = held.filter(|(held, _)| *held == meta) {
            return Some(Arc::clone(ids));
        }
        let name = path.file_name().unwrap_or_default().to_string_lossy();
        let read = || {
            fault::tick();
            match fs::read(&path) {
                // A folder of that name is no page, now or later.
                Err(_) if path.is_dir() => Ok(None),
                read => read.map(Some),
            }
        };
        let found = self.read_settled(&name, false, &read);
        self.is_whole &= found.is_ok();
        let Ok(Some(bytes)) = found else {
            return self.cache.pages.get(&path).map(|(_, ids)| Arc::clone(ids));
        };
        let text = String::from_utf8_lossy(&bytes).replace("\r\n", "\n").replace('\r', "\n");
        let ids = Arc::new(list_answer_ids(&text));
        self.cache.pages.insert(path, (meta, Arc::clone(&ids)));
        Some(ids)
    }
}

/// The position that a number read from a file's name gives.
pub fn to_position((_, digits): &(usize, String)) -> Option<usize> {
    if digits.is_empty() { Some(0) } else { digits.parse().ok() }
}

/// The code points that begin a request file's name, which order two requests.
pub fn stamp_of(name: &str) -> Vec<u32> {
    codes(name).take(STAMP).collect()
}

/// Whether Python's `str.isspace` takes `c`.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `str.strip`.
pub fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

/// The words of `text` on one line.
pub fn join_words(text: &str) -> String {
    text.split(is_space).filter(|word| !word.is_empty()).collect::<Vec<_>>().join(" ")
}

/// The title on one line; a review with none is named by the file name of its
/// first document.
pub fn read_title(request: &Request, id: &str) -> String {
    join_words(match request.title.as_deref() {
        Some(title) if !strip(title).is_empty() => title,
        _ => request.files.first().map_or(id, |file| pypath::name(file)),
    })
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub const PAGE: &str = "<fieldset data-answer-id=\"q1\"></fieldset>";
    pub const ID: &str = "20261110T090000-abc001";

    /// An empty vault in a folder of its own.
    pub fn make_vault(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("crs-waiting-{name}-{}", std::process::id()));
        let vault = folder.join(".compass");
        fs::create_dir_all(vault.join("tmp").join("review")).unwrap();
        fs::create_dir_all(vault.join("specs")).unwrap();
        vault
    }

    pub fn write(vault: &Path, name: &str, text: &str) {
        fs::write(vault.join(name), text).unwrap();
    }

    fn request(title: &str) -> String {
        format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html", "title": "{title}", "revisable": true}}"#)
    }

    /// A `Project` holds what it parsed; each step changes one file and the
    /// next reading has to follow it.
    #[test]
    fn a_second_reading_follows_every_change() {
        let vault = make_vault("cache");
        let request_name = format!("tmp/review/{ID}.request.json");
        let notes_name = format!("tmp/review/{ID}.notes.0.json");
        let mut project = Project::open(&vault);
        let titles = |project: &mut Project| {
            project.read_waiting(false).reviews.into_iter().map(|w| w.title).collect::<Vec<_>>()
        };
        assert!(titles(&mut project).is_empty());

        write(&vault, "specs/a.html", PAGE);
        write(&vault, &request_name, &request("Seeds"));
        assert_eq!(titles(&mut project), ["Seeds"], "a request added");

        write(&vault, &request_name, &request("Seeds, all of them"));
        assert_eq!(titles(&mut project), ["Seeds, all of them"], "a request rewritten");

        write(&vault, &format!("tmp/review/{ID}.verdict.json"), &format!(r#"{{"id": "{ID}", "verdict": "approved"}}"#));
        assert_eq!(titles(&mut project).len(), 1, "answered with a question open");

        write(&vault, &notes_name, r#"{"answers": {"q1": {"choice": "beans"}}}"#);
        assert!(titles(&mut project).is_empty(), "notes added");

        write(&vault, &notes_name, r#"{"answers": {"q1": {"choice": ""}}}"#);
        assert_eq!(titles(&mut project).len(), 1, "notes rewritten");

        write(&vault, "specs/a.html", "<p>no question left</p>");
        assert!(titles(&mut project).is_empty(), "the page rewritten");

        write(&vault, "specs/a.html", PAGE);
        fs::remove_file(vault.join(&notes_name)).unwrap();
        assert_eq!(titles(&mut project).len(), 1, "notes removed");

        fs::remove_file(vault.join(&request_name)).unwrap();
        assert!(titles(&mut project).is_empty(), "the request removed");
        assert!(project.cache.requests.is_empty(), "a removed request stays held");

        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    #[test]
    fn requests_are_listed_in_the_order_python_sorts_them() {
        let vault = make_vault("order");
        for name in ["_x", "ax", "Bx"] {
            write(&vault, &format!("tmp/review/20261223T120000-{name}{REQUEST}"), "{}");
        }
        let listing = Project::open(&vault).list_folder();
        let found: Vec<&str> = listing.requests().map(|name| &name[16..18]).collect();
        let folds = cfg!(any(windows, target_os = "macos"));
        assert_eq!(found, if folds { ["_x", "ax", "Bx"] } else { ["Bx", "_x", "ax"] });
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    /// A page or a notes file that another process holds is read again at the
    /// next look, and until then it counts as it was read before.
    #[cfg(windows)]
    #[test]
    fn a_held_page_or_notes_file_is_read_again_at_the_next_look() {
        use std::os::windows::fs::OpenOptionsExt;

        let vault = make_vault("held-page");
        let text = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html", "revisable": true}}"#);
        write(&vault, &format!("tmp/review/{ID}{REQUEST}"), &text);
        write(&vault, &format!("tmp/review/{ID}.verdict.json"), &format!(r#"{{"id": "{ID}", "verdict": "approved"}}"#));
        write(&vault, &format!("tmp/review/{ID}.verdict.taken"), "");
        write(&vault, "specs/a.html", PAGE);
        let hold = |name: &str| fs::OpenOptions::new().read(true).share_mode(0).open(vault.join(name)).unwrap();
        let read = |project: &mut Project| {
            let found = project.read_waiting(true);
            (found.reviews.len(), found.is_whole)
        };
        let mut project = Project::open(&vault);
        let held = hold("specs/a.html");
        assert_eq!(read(&mut project), (0, false), "a page never read");
        drop(held);
        assert_eq!(read(&mut project), (1, true));
        write(&vault, "specs/a.html", &format!("{PAGE} "));
        let held = hold("specs/a.html");
        assert_eq!(read(&mut project), (1, false), "a page read before");
        drop(held);

        let notes = format!("tmp/review/{ID}.notes.0.json");
        write(&vault, &notes, r#"{"answers": {"q1": {"choice": "yes"}}}"#);
        assert_eq!(read(&mut project), (0, true));
        write(&vault, &notes, r#"{"answers": {"q1": {"choice": "yes"}}, "notes": []}"#);
        let held = hold(&notes);
        assert_eq!(read(&mut project), (0, false), "notes read before");
        assert!(!read(&mut Project::open(&vault)).1, "notes never read");
        drop(held);
        assert_eq!(read(&mut project), (0, true));
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    /// Another process that keeps a request from being read does not take its
    /// review off the list.
    #[cfg(windows)]
    #[test]
    fn a_request_that_is_held_open_stays_as_it_was_read() {
        use std::os::windows::fs::OpenOptionsExt;

        let vault = make_vault("held");
        let name = format!("tmp/review/{ID}.request.json");
        write(&vault, &name, &request("Seeds"));
        let mut project = Project::open(&vault);
        assert!(project.read_waiting(true).is_whole);
        write(&vault, &name, &request("Seeds, all of them"));
        let held = fs::OpenOptions::new().read(true).share_mode(0).open(vault.join(&name)).unwrap();
        let found = project.read_waiting(true);
        assert_eq!((found.reviews[0].title.as_str(), found.is_whole), ("Seeds", false));
        drop(held);
        let found = project.read_waiting(true);
        assert_eq!((found.reviews[0].title.as_str(), found.is_whole), ("Seeds, all of them", true));
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
