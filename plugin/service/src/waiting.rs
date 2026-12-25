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
use std::collections::{HashMap, HashSet};
use std::ffi::OsString;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError, Weak};
use std::time::{SystemTime, UNIX_EPOCH};
use std::{fs, io};

use crate::fault::{self, Context};
use crate::locks::{REST, TRIES, is_held};
use crate::order;
use crate::project::STACK;
use crate::pypath::{self, Resolver, plain};
use crate::pytext::{parse_iso, read_number};
use crate::pyvalue::{self, Value, codes, from_os, to_os};
use crate::review::list_answer_ids;
use crate::status::Turns;

/// How long an answered review takes revisions after its newest answer.
pub const REVISE_SECONDS: f64 = 24.0 * 3600.0;
const STAMP: usize = 15;
/// The most request files whose first open is left to the one reading.
const MANY_REQUESTS: usize = 32;
/// The threads that open more of them.
const OPENERS: usize = 8;
/// The most sessions whose last turn is held.
const TURNS_HELD: usize = 256;
/// A time younger than this may stay the same at the next change: a file
/// system counts time in steps, of up to 2 s.
const STEP: f64 = 2.0;
pub const REQUEST: &str = ".request.json";
/// How much later than its file's time the time an answer names can be, as
/// where two clocks differ.
const CLOCK_SLACK: f64 = 60.0;

pub fn now_seconds() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64())
}

/// The time and size of a file or folder.
#[derive(Clone, Copy, PartialEq, Hash)]
pub struct Meta {
    mtime_ns: i128,
    size: u64,
}

/// Whether `error` says that nothing is there to read. A share that does not
/// answer, whose errors Rust gives the same kind, is no such case.
pub fn is_absence(error: &io::Error) -> bool {
    /// `ERROR_BAD_NETPATH` and `ERROR_BAD_NET_NAME`.
    const SILENT: [i32; 2] = [53, 67];
    matches!(error.kind(), io::ErrorKind::NotFound | io::ErrorKind::NotADirectory)
        && !(cfg!(windows) && error.raw_os_error().is_some_and(|code| SILENT.contains(&code)))
}

impl Meta {
    pub fn of(metadata: &fs::Metadata) -> Self {
        let mtime_ns = metadata.modified().map_or(0, |at| match at.duration_since(UNIX_EPOCH) {
            Ok(after) => after.as_nanos() as i128,
            Err(before) => -(before.duration().as_nanos() as i128),
        });
        Self { mtime_ns, size: metadata.len() }
    }

    /// Of what `path` names, None when nothing opens there.
    pub fn look(path: &Path) -> Option<Self> {
        Self::find(path).ok().flatten()
    }

    /// Of what `path` names, None when nothing is there. The error is of a path
    /// that cannot be looked at now.
    pub fn find(path: &Path) -> io::Result<Option<Self>> {
        fault::tick();
        #[cfg(windows)]
        if let Some(found) = Self::query(path) {
            return Ok(found);
        }
        match fs::metadata(path) {
            Err(error) if is_absence(&error) => Ok(None),
            found => found.map(|metadata| Some(Self::of(&metadata))),
        }
    }

    /// `find` by the one call that opens no handle, a fraction of the cost. It
    /// reads the record of the file itself, which is up to date where an entry of
    /// a folder listing is not: after a write through another hard link, or by a
    /// program that still has the file open. None where it does not tell: for a
    /// link, a long path, and an error.
    #[cfg(windows)]
    fn query(path: &Path) -> Option<Option<Self>> {
        use std::os::windows::ffi::OsStrExt;

        use windows_sys::Win32::Foundation::{ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, GetLastError};
        use windows_sys::Win32::Storage::FileSystem::{
            FILE_ATTRIBUTE_REPARSE_POINT, GetFileAttributesExW, GetFileExInfoStandard, WIN32_FILE_ATTRIBUTE_DATA,
        };

        /// From 1601, where Windows counts from, to 1970, in steps of 100 ns.
        const EPOCH: i128 = 116_444_736_000_000_000;
        /// The path length that every call of Windows takes.
        const SHORT: usize = 240;
        let wide: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
        if wide.len() > SHORT || wide[..wide.len() - 1].contains(&0) || !path.is_absolute() {
            return None;
        }
        let mut data = WIN32_FILE_ATTRIBUTE_DATA::default();
        // SAFETY: `wide` ends in NUL, and `data` is the structure that `GetFileExInfoStandard` fills.
        if unsafe { GetFileAttributesExW(wide.as_ptr(), GetFileExInfoStandard, (&raw mut data).cast()) } == 0 {
            // SAFETY: takes no pointer.
            let error = unsafe { GetLastError() };
            return matches!(error, ERROR_FILE_NOT_FOUND | ERROR_PATH_NOT_FOUND).then_some(None);
        }
        if data.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return None;
        }
        let join = |high: u32, low: u32| (u64::from(high) << 32) | u64::from(low);
        let written = join(data.ftLastWriteTime.dwHighDateTime, data.ftLastWriteTime.dwLowDateTime);
        let mtime_ns = (i128::from(written) - EPOCH) * 100;
        Some(Some(Self { mtime_ns, size: join(data.nFileSizeHigh, data.nFileSizeLow) }))
    }

    /// The time, in seconds since the epoch.
    #[inline(never)]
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

/// A file or folder as it was when it was read.
#[derive(Clone)]
pub struct Seen {
    pub path: PathBuf,
    /// None for one that was not there.
    pub meta: Option<Meta>,
    /// Whether every later change shows in the time or the size.
    pub settled: bool,
}

impl Seen {
    pub fn new(path: PathBuf, meta: Option<Meta>) -> Self {
        let settled = meta.is_none_or(Meta::is_settled);
        Self { path, meta, settled }
    }

    pub fn look(path: PathBuf) -> Self {
        let meta = Meta::look(&path);
        Self::new(path, meta)
    }

    /// One that has yet to be read.
    pub fn unread(path: PathBuf) -> Self {
        Self { path, meta: None, settled: false }
    }

    /// Whether it has the time and size it had.
    pub fn is_unchanged(&self) -> bool {
        Meta::find(&self.path).is_ok_and(|meta| meta == self.meta)
    }

    /// Whether it is certain to be as it was read.
    pub fn is_same(&self) -> bool {
        self.settled && self.is_unchanged()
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

/// What stands for `item`.
fn hash_of(item: impl Hash) -> u64 {
    let mut hasher = DefaultHasher::new();
    item.hash(&mut hasher);
    hasher.finish()
}

/// Whether the file `name` is a lock, or is still being written.
fn is_draft(name: &str) -> bool {
    name.ends_with(".tmp") || name.ends_with(".lock")
}

/// The key of the review that the file `name` is of, None for a file of none.
pub fn find_key(name: &str) -> Option<u64> {
    name.split_once('.').filter(|(id, _)| !is_draft(name) && is_filed(id)).map(|(id, _)| hash_of(&*fold(id)))
}

/// The files of one review in a listing.
pub struct Filed<'a> {
    /// The key of the review.
    pub key: u64,
    /// Stands for the names, times and sizes of its files.
    pub print: u64,
    /// The name of its request file.
    pub request: Option<&'a str>,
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
    /// The listing of `folder`, empty for one that is not there. The error is of
    /// a folder that is there and cannot be listed now, whose files are unknown.
    fn read(folder: &Path) -> io::Result<Self> {
        fault::tick();
        let found = match fs::read_dir(folder) {
            Err(error) if is_absence(&error) => return Ok(Self::default()),
            found => found?,
        };
        let mut entries = Vec::new();
        for entry in found {
            let entry = entry?;
            fault::tick();
            let name = from_os(&entry.file_name());
            // A link has the size and time of the file it names, as `stat` gives them.
            let linked = entry.file_type().is_ok_and(|kind| kind.is_symlink());
            let metadata = if linked { fs::metadata(entry.path()) } else { entry.metadata() };
            let meta = match metadata {
                Err(error) if !linked && !is_absence(&error) => return Err(error),
                metadata => metadata.ok().map(|metadata| Meta::of(&metadata)),
            };
            entries.push(Entry { fold: fold(&name).into_owned(), meta, name });
        }
        order::sort_by(&mut entries, |a, b| (&a.fold, &a.name).cmp(&(&b.fold, &b.name)));
        Ok(Self(entries))
    }

    /// The listing that holds the file `name` of `folder` alone.
    fn of_file(folder: &Path, name: &str) -> Self {
        let meta = Meta::look(&folder.join(to_os(name)));
        Self(vec![Entry { fold: fold(name).into_owned(), meta, name: name.to_string() }])
    }

    /// The names of the request files.
    pub fn requests(&self) -> impl DoubleEndedIterator<Item = &str> {
        self.0.iter().map(|entry| entry.name.as_str()).filter(|name| name.ends_with(REQUEST))
    }

    /// The files of each review, in the order of the listing.
    pub fn reviews(&self) -> Vec<Filed<'_>> {
        let mut found: Vec<Filed> = Vec::new();
        let mut last = "";
        for Entry { fold, name, meta } in &self.0 {
            let Some((id, _)) = fold.split_once('.') else {
                continue;
            };
            if is_draft(name) {
                continue;
            }
            if found.is_empty() || id != last {
                found.push(Filed { key: hash_of(id), print: 0, request: None });
                last = id;
            }
            if let Some(filed) = found.last_mut() {
                filed.print = hash_of((filed.print, name, meta));
                if meta.is_some() && name.strip_suffix(REQUEST).is_some_and(is_filed) {
                    filed.request = Some(name);
                }
            }
        }
        found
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
    pub title: Option<String>,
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

    /// The position of the page that the part `text` of an address names.
    pub fn read_position(&self, text: &str) -> Result<usize, NoPage> {
        if !(1..=6).contains(&text.len()) || !text.bytes().all(|byte| byte.is_ascii_digit()) {
            return Err(NoPage::NotANumber);
        }
        let position = text.parse().map_err(|_| NoPage::NotANumber)?;
        if position < self.files.len() && self.is_page(position) { Ok(position) } else { Err(NoPage::NotListed) }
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
pub fn split_extension(name: &str) -> (&str, &str) {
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
        Err(error) if is_absence(&error) => return Ok(None),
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

/// What was read of one file.
struct Held<T> {
    /// The file from before it was read, None where nobody looked.
    meta: Option<Meta>,
    /// The one reading it counts for while a later change may not show in `meta`,
    /// `SETTLED` for every reading, 0 for none.
    reading: u64,
    value: Arc<T>,
}

const SETTLED: u64 = u64::MAX;

/// What was read of files of one kind, by what names them.
struct Shelf<K, T> {
    held: Mutex<HashMap<K, Held<T>>>,
    /// Whether something was replaced or taken off since it was last asked.
    is_replaced: AtomicBool,
}

impl<K, T> Default for Shelf<K, T> {
    fn default() -> Self {
        Self { held: Mutex::default(), is_replaced: AtomicBool::new(false) }
    }
}

impl<K: Eq + Hash, T> Shelf<K, T> {
    fn lock(&self) -> MutexGuard<'_, HashMap<K, Held<T>>> {
        self.held.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn len(&self) -> usize {
        self.lock().len()
    }

    fn is_empty(&self) -> bool {
        self.len() == 0
    }

    fn retain(&self, is_kept: impl Fn(&K) -> bool) {
        let mut held = self.lock();
        let before = held.len();
        held.retain(|key, _| is_kept(key));
        self.is_replaced.fetch_or(held.len() < before, Relaxed);
    }

    #[cfg(test)]
    fn keys(&self) -> impl Iterator<Item = K>
    where
        K: Clone,
    {
        self.lock().keys().cloned().collect::<Vec<K>>().into_iter()
    }
}

/// What was read of the files of one vault, for every `Project` of it.
#[derive(Default)]
struct Cache {
    /// By the folded names of their files, as `objects`.
    requests: Shelf<String, Request>,
    objects: Shelf<String, Value>,
    /// The questions of each page.
    pages: Shelf<PathBuf, Vec<String>>,
    /// The last record of a turn read of each session.
    turns: Shelf<String, Value>,
    /// Counts the readings.
    readings: AtomicU64,
    /// Counts the calls of `Project::forget`.
    forgets: AtomicU64,
}

impl Cache {
    /// The cache of `vault`, which every `Project` open for it shares.
    fn of(vault: &Path) -> Arc<Self> {
        static OPEN: Mutex<Vec<(PathBuf, Weak<Cache>)>> = Mutex::new(Vec::new());
        let mut open = OPEN.lock().unwrap_or_else(PoisonError::into_inner);
        open.retain(|(_, cache)| cache.strong_count() > 0);
        if let Some(cache) = open.iter().find(|(held, _)| held == vault).and_then(|(_, cache)| cache.upgrade()) {
            return cache;
        }
        let cache = Arc::<Self>::default();
        open.push((vault.to_path_buf(), Arc::downgrade(&cache)));
        cache
    }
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

/// What a request is told that needs a file which cannot be read, for the reason
/// `why`.
pub fn word_unread(why: &str) -> String {
    format!("A file of this review cannot be read now. Try again. ({why})")
}

/// The status and the words of the answer to a request for a review that
/// `Reader::find` did not find, for the reason `why`.
pub fn word_missing(why: Option<String>) -> (u16, String) {
    why.map_or_else(|| (404, "no such review".to_string()), |why| (409, word_unread(&why)))
}

/// Why the page of a review is not to be opened.
pub enum NoPage {
    /// The review was not found, for the reason that `Reader::find` gives.
    Missing(Option<String>),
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

/// Whether one review waits on the human, and what changes that beside the
/// files of the review folder.
pub struct Judged {
    /// The review, None when it does not wait.
    pub waiting: Option<Waiting>,
    /// The pages whose questions were looked for.
    pub pages: Files,
    /// When the review is to be judged again with no file changed, in seconds since
    /// the epoch: when time alone takes it off the list, or a change of a file that
    /// was just written would show.
    pub ends: Option<f64>,
}

/// One review as the main page lists it.
#[derive(Clone)]
pub struct Row {
    /// The name of its request file, without `.request.json`.
    stem: String,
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

/// Files, each looked at before it was read.
pub type Files = Vec<Seen>;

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
    /// Whether every file asked for could be read. One that could not counts as
    /// it was read before.
    pub is_whole: bool,
    /// The stems of the reviews that `answered` counts.
    open: HashSet<String>,
    /// The stems of the reviews that are over with no `.closed`.
    over: HashSet<String>,
    /// The stems of the reviews that hang on a file that could not be read and
    /// was not read before.
    unknown: HashSet<String>,
    /// The stems of the reviews judged with a later request lacking for that reason,
    /// which can only end them.
    may_be_over: HashSet<String>,
}

impl Default for Rows {
    fn default() -> Self {
        Self {
            waiting: Vec::new(),
            ended: Vec::new(),
            answered: 0,
            files: Files::new(),
            until: f64::INFINITY,
            is_whole: true,
            open: HashSet::new(),
            over: HashSet::new(),
            unknown: HashSet::new(),
            may_be_over: HashSet::new(),
        }
    }
}

impl Rows {
    /// Has the reviews that hang on a file that could not be read stand as they
    /// do in `last`, where they stand in it.
    pub fn keep_unknown(&mut self, last: &Self) {
        let is_listed = |stem: &String| last.waiting.iter().chain(&last.ended).any(|row| row.stem == *stem);
        let mut kept = std::mem::take(&mut self.unknown);
        kept.retain(|stem| last.open.contains(stem) || last.over.contains(stem) || is_listed(stem));
        kept.extend(std::mem::take(&mut self.may_be_over).into_iter().filter(|stem| last.over.contains(stem)));
        for (rows, last) in [(&mut self.waiting, &last.waiting), (&mut self.ended, &last.ended)] {
            rows.retain(|row| !kept.contains(&row.stem));
            rows.extend(last.iter().filter(|row| kept.contains(&row.stem)).cloned());
            order::sort_by(rows, newest_first);
        }
        for (stems, last) in [(&mut self.open, &last.open), (&mut self.over, &last.over)] {
            stems.retain(|stem| !kept.contains(stem));
            stems.extend(last.intersection(&kept).cloned());
        }
        self.answered = self.open.len();
    }
}

/// One project: its vault and what has been read of it, which the projects open
/// for one vault share.
pub struct Project {
    root: PathBuf,
    vault: PathBuf,
    review: PathBuf,
    cache: Arc<Cache>,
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
        let cache = Cache::of(&vault);
        Self { root, vault, review, cache, time: None }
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
    pub fn list_folder(&self) -> io::Result<Listing> {
        Listing::read(&self.review)
    }

    /// The request file of the review `id` as it is now, for a `read` that asks
    /// for nothing else of the review folder.
    pub fn list_request(&self, id: &str) -> Listing {
        Listing::of_file(&self.review, &format!("{id}{REQUEST}"))
    }

    /// A reading of the reviews in `listing`, which takes the folder as one
    /// state and reads a file of it once.
    pub fn read<'a>(&'a mut self, listing: &'a Listing) -> Reader<'a> {
        Reader {
            now: self.now(),
            root: &self.root,
            vault: &self.vault,
            review: &self.review,
            cache: &self.cache,
            listing,
            obsidian: OnceCell::new(),
            resolver: Resolver::default(),
            any_case: false,
            is_for_one: false,
            later: None,
            opened: None,
            turns: Turns::default(),
            number: self.cache.readings.fetch_add(1, Relaxed) + 1,
            is_whole: true,
            is_unknown: false,
            is_recent: false,
            is_later_unknown: false,
            is_later_asked: false,
            is_deciding: false,
            unread: None,
            waited: None,
        }
    }

    /// Has the files `names` of the review folder read again even where their
    /// time and size stay the same.
    pub fn forget<'n>(&mut self, names: impl Iterator<Item = &'n str>) {
        self.cache.forgets.fetch_add(1, Relaxed);
        for name in names {
            let name = &*fold(name);
            if let Some(held) = self.cache.objects.lock().get_mut(name) {
                held.reading = 0;
            }
            if let Some(held) = self.cache.requests.lock().get_mut(name) {
                held.reading = 0;
            }
        }
    }

    /// The reviews that wait on the human, newest request first. The error is of a
    /// review folder that cannot be listed now.
    pub fn read_waiting(&mut self) -> io::Result<Vec<Waiting>> {
        let listing = self.list_folder()?;
        let mut reader = self.read(&listing);
        let mut found: Vec<Waiting> = listing.requests().filter_map(|name| reader.judge(name).waiting).collect();
        sort_waiting(&mut found);
        reader.forget_removed();
        Ok(found)
    }

    /// The review folder.
    pub fn review_folder(&self) -> &Path {
        &self.review
    }

    /// What the main page shows of the reviews, those over with an answer at
    /// most `window` seconds old, and of these the `most` newest. A page to read
    /// is not among them. An answer is not written before the time it names, so
    /// the times of the answer files, which the listing gives, say which of the
    /// reviews that are over have to be opened. The error is of a review folder
    /// that cannot be listed now.
    pub fn read_rows(&mut self, window: f64, most: usize) -> io::Result<Rows> {
        let mut rows = Rows::default();
        let listing = self.list_folder()?;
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
                let request = reader.request(name).filter(|request| !request.read_only);
                let id = request.as_ref().and_then(|request| request.id.as_ref()?.as_str());
                let (Some(request), Some(id)) = (&request, id) else {
                    // One that is still being written, is held, or is no review to answer.
                    rows.files.extend(reader.take_opened());
                    reader.note_unknown(stem, &mut rows);
                    continue;
                };
                let waits = reader.is_waiting(name, request);
                if waits || matches!(reader.standing(name, stem), Standing::Open(_)) {
                    if waits {
                        let title = read_title(request, id);
                        waiting.push((Waiting { sent: meta.mtime_ns, id: id.into(), title }, stem));
                    } else {
                        rows.open.insert(stem.to_string());
                    }
                    rows.until = reader.find_end(name, request).map_or(rows.until, |end| end.min(rows.until));
                    rows.files.extend(reader.take_opened());
                    reader.note_unknown(stem, &mut rows);
                    continue;
                }
                // A later request that is not known cannot open it again.
                reader.is_later_asked = false;
                reader.note_unknown(stem, &mut rows);
                rows.over.insert(stem.to_string());
            }
            if let Some(written) = reader.last_answer_file(name).filter(|at| at + CLOCK_SLACK >= now - window) {
                over.push((written, name));
            }
            reader.take_opened();
        }
        rows.answered = rows.open.len();
        order::sort_by(&mut waiting, |(a, _), (b, _)| compare_waiting(a, b));
        let row = |(held, stem): (Waiting, &str)| Row {
            stem: stem.to_string(),
            id: held.id.to_string(),
            title: held.title,
            at: held.sent as f64 / 1e9,
        };
        rows.waiting = waiting.into_iter().map(row).collect();
        reader.add_ended(&mut rows, over, window, most);
        rows.is_whole = reader.is_whole;
        reader.forget_removed();
        Ok(rows)
    }

    /// The request file of the review `id`, a name of letters, digits, `_` and
    /// `-`, and the surface it names, empty when it names none; None when no
    /// request file is of that review. The error is of a file that cannot be read
    /// now.
    pub fn find_request(&self, id: &str) -> io::Result<Option<(PathBuf, String)>> {
        let path = self.review.join(format!("{id}{REQUEST}"));
        let body = read_object(&path)?.filter(|body| body.get("id").and_then(Value::as_str) == Some(id));
        Ok(body.map(|body| (path, body.get("surface").and_then(Value::as_str).unwrap_or_default().to_string())))
    }

    /// The waiting list as JSON: `[{"id", "title"}]`.
    pub fn format_waiting(&mut self) -> io::Result<String> {
        Ok(format_list(&self.read_waiting()?, |out, Waiting { id, title, .. }| {
            out.push_str("{\"id\":");
            pyvalue::write_string(out, id);
            out.push_str(",\"title\":");
            pyvalue::write_string(out, title);
            out.push('}');
        }))
    }

    /// `(id, ends)` of each request file whose review is not over: `id` is the
    /// file's name without `.request.json`, and `ends` the time age ends the
    /// review, None when it does not. A request that cannot be read yet is not
    /// over. With them, the latest end of a review that age ended. Times are in
    /// seconds since the epoch. The error is of a review folder that cannot be
    /// listed now.
    pub fn list_open(&mut self) -> io::Result<OpenReviews> {
        let listing = self.list_folder()?;
        let mut reader = self.read(&listing).in_any_case();
        reader.open_requests();
        let mut found = Vec::new();
        let mut last_aged: Option<f64> = None;
        for Entry { name, .. } in &listing.0 {
            let Some(stem) = name.strip_suffix(REQUEST) else {
                continue;
            };
            let was_whole = std::mem::replace(&mut reader.is_whole, true);
            let standing = reader.standing(name, stem);
            let is_whole = std::mem::replace(&mut reader.is_whole, was_whole);
            match standing {
                Standing::Open(ends) => found.push((stem.to_string(), ends)),
                // With a file that cannot be read now, nothing says that it is over.
                _ if !is_whole => found.push((stem.to_string(), None)),
                Standing::Aged(at) => last_aged = Some(last_aged.map_or(at, |last| last.max(at))),
                Standing::Over => {}
            }
        }
        reader.forget_removed();
        Ok((found, last_aged))
    }

    /// The folder of the page at `position` of the review `id`, a review that is
    /// not over; None when the request names no surface that places its
    /// documents. While the review folder cannot be listed, the request file
    /// alone says that the review is open.
    pub fn open_page(&mut self, id: &str, position: &str) -> Result<Option<PathBuf>, NoPage> {
        let listing = self.list_folder().unwrap_or_else(|_| self.list_request(id));
        let mut reader = self.read(&listing).in_any_case().for_one();
        // A held request is waited for, once for a page.
        reader.decide(true);
        let (name, request) = reader.find(id).map_err(NoPage::Missing)?;
        reader.decide(false);
        // With a file that cannot be read now, nothing says that it is over.
        if reader.has_ended(&name) && reader.is_whole {
            return Err(NoPage::Over);
        }
        let position = request.read_position(position)?;
        Ok(reader.locate(&request, position).and_then(|path| path.parent().map(Path::to_path_buf)))
    }

    /// The reviews that are not over as JSON: `[{"id", "ends"}]`.
    pub fn format_open(&mut self) -> io::Result<String> {
        Ok(format_list(&self.list_open()?.0, |out, (id, ends)| {
            out.push_str("{\"id\":");
            pyvalue::write_string(out, id);
            out.push_str(",\"ends\":");
            out.push_str(&ends.map_or_else(|| "null".to_string(), |at| at.to_string()));
            out.push('}');
        }))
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
    cache: &'a Cache,
    pub listing: &'a Listing,
    pub now: f64,
    obsidian: OnceCell<Option<PathBuf>>,
    pub resolver: Resolver,
    /// Whether a later request's file may end in any case on Windows, as the
    /// glob of `has_ended` finds it; `list_waiting_reviews` searches a listing
    /// by the exact name.
    any_case: bool,
    /// Whether `later` holds only the documents asked for.
    is_for_one: bool,
    /// The requests after a stamp, by the documents they list, with that stamp.
    later: Option<(Vec<u32>, HashMap<OsString, Later>)>,
    /// The answers, notes and pages looked at, where they are asked for.
    opened: Option<Files>,
    /// The sessions that own the reviews, with their last turns.
    pub turns: Turns,
    /// The number of this reading among those of the cache.
    number: u64,
    /// Whether every file asked for could be read. One that could not counts as it
    /// was read before.
    pub is_whole: bool,
    /// Whether one that could not be was not read before either.
    pub is_unknown: bool,
    /// Whether a file's time is so new that a later change may not show in it.
    is_recent: bool,
    /// Whether `later` lacks a request for that reason.
    is_later_unknown: bool,
    /// Whether the later requests were asked for with one of them lacking, since
    /// the last `note_unknown`.
    is_later_asked: bool,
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
    /// This reading, with a later request's file found as `has_ended` finds it.
    pub fn in_any_case(mut self) -> Self {
        self.any_case = cfg!(windows);
        self
    }

    /// This reading, for the state of one review or a few: a review asked for after
    /// another has the requests looked through again.
    pub fn for_one(mut self) -> Self {
        self.is_for_one = true;
        self
    }

    /// What `read` makes of the file at `path`, which `shelf` holds as `key`, None
    /// for a file that is not there or not whole. It is read when `meta` is not the
    /// one it was read with, or is None. While another program keeps the file from
    /// being read, it is what the file held when it was read before, and `unread`
    /// refuses the decision that it was read for.
    fn keep<K: Eq + Hash, T>(
        &mut self,
        shelf: &Shelf<K, T>,
        key: K,
        path: &Path,
        meta: Option<Meta>,
        read: &dyn Fn(&Path) -> io::Result<Option<T>>,
    ) -> Option<Arc<T>> {
        let held = shelf.lock().get(&key).map(|held| (held.meta, held.reading, Arc::clone(&held.value)));
        if held.as_ref().is_some_and(|(held, reading, _)| self.is_current(*held, *reading, meta)) {
            return held.map(|(_, _, value)| value);
        }
        let is_settled = meta.is_some_and(Meta::is_settled);
        self.is_recent |= meta.is_some() && !is_settled;
        let forgets = self.cache.forgets.load(Relaxed);
        let mut value = None;
        let done = self.settle(path, &mut || {
            value = read(path)?;
            Ok(value.is_some())
        });
        if done.is_err() {
            self.is_whole = false;
            self.is_unknown |= held.is_none();
            return held.map(|(_, _, value)| value);
        }
        let value = value.map(Arc::new);
        let mut kept = shelf.lock();
        let former = match &value {
            Some(value) => {
                let is_settled = is_settled && forgets == self.cache.forgets.load(Relaxed);
                let reading = if is_settled { SETTLED } else { self.number };
                kept.insert(key, Held { meta, reading, value: Arc::clone(value) })
            }
            None => kept.remove(&key),
        };
        drop(kept);
        shelf.is_replaced.fetch_or(former.is_some(), Relaxed);
        value
    }

    /// Whether what was read in the reading `reading` of a file that was `held`
    /// then counts for the file that is `meta` now.
    fn is_current(&mut self, held: Option<Meta>, reading: u64, meta: Option<Meta>) -> bool {
        let is_current = meta.is_some() && held == meta && (reading == SETTLED || reading == self.number);
        self.is_recent |= is_current && reading != SETTLED;
        is_current
    }

    /// Runs `read`, which reads the file at `path` and says whether it found
    /// anything. For a decision it runs again for a second while it gives an error
    /// or finds nothing in a notes file; `unread` then says so.
    pub fn settle(&mut self, path: &Path, read: &mut dyn FnMut() -> io::Result<bool>) -> io::Result<()> {
        // One such file is enough to decide nothing.
        let mut left = if self.is_deciding && self.unread.is_none() { TRIES } else { 1 };
        loop {
            let found = read();
            if !self.is_deciding {
                return found.map(drop);
            }
            let name = path.file_name().unwrap_or_default().to_string_lossy();
            let why = match &found {
                Err(_) | Ok(false) if is_notes_file(&name) => "is absent or not yet whole",
                Err(error) if is_held(error) => "is held open by another process",
                Err(_) => "is there and gives an error",
                Ok(_) => return Ok(()),
            };
            self.waited.get_or_insert_with(|| format!("{name} {why}"));
            left -= 1;
            if left == 0 {
                self.unread.get_or_insert_with(|| format!("{name} {why}"));
                return found.map(drop);
            }
            fault::rest(REST);
        }
    }

    /// Reads for a decision from here on, or no longer. The newer requests are
    /// looked for again where a file could not be read: a request that was held is
    /// not in the index.
    pub fn decide(&mut self, is_deciding: bool) {
        self.is_deciding = is_deciding;
        if !self.is_whole {
            self.later = None;
        }
    }

    /// Adds the newest `most` of the reviews `over` to `rows`, those answered in
    /// the last `window` seconds. Each is given with the time of its last answer
    /// file and the name of its request file.
    #[inline(never)]
    fn add_ended(&mut self, rows: &mut Rows, mut over: Vec<(f64, &str)>, window: f64, most: usize) {
        order::sort_by(&mut over, |a, b| b.0.total_cmp(&a.0));
        let mut ended: Vec<(Row, Files)> = Vec::new();
        for (written, name) in over {
            if ended.len() >= most && ended.last().is_some_and(|(last, _)| last.at > written + CLOCK_SLACK) {
                break;
            }
            let request = self.request(name).filter(|request| !request.read_only);
            let stem = stem_of(name);
            self.note_unknown(stem, rows);
            let Some(request) = request else {
                continue;
            };
            let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                continue;
            };
            let answers = self.read_answers(name, &request);
            let at = self.find_last_written(&answers.files);
            let opened = self.take_opened();
            self.note_unknown(stem, rows);
            if at.is_none() {
                // An answer that is still being written.
                rows.files.extend(opened);
                continue;
            }
            if let Some(at) = at.filter(|at| self.now - at <= window) {
                let row = Row { stem: stem.to_string(), id: id.to_string(), title: read_title(&request, id), at };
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
    }

    /// Notes in `rows` whether the review of the request file `stem` was judged
    /// without a file that is there, since the last call of this.
    fn note_unknown(&mut self, stem: &str, rows: &mut Rows) {
        let is_later_asked = std::mem::take(&mut self.is_later_asked);
        if std::mem::take(&mut self.is_unknown) {
            rows.unknown.insert(stem.to_string());
        } else if is_later_asked {
            rows.may_be_over.insert(stem.to_string());
        }
    }

    /// The files looked at since the last call of this.
    fn take_opened(&mut self) -> Files {
        self.opened.as_mut().map(std::mem::take).unwrap_or_default()
    }

    /// The time and size of the file `name` at `path`, None for one that is not
    /// listed. Where the files looked at are asked for, it is that of the file
    /// itself, whose entry in the listing can be older.
    fn look_at(&mut self, name: &str, path: &Path) -> Option<Meta> {
        let meta = self.listing.get(name)?;
        let Some(opened) = &mut self.opened else {
            return Some(meta);
        };
        if let Some(held) = opened.iter().find(|held| held.path == path) {
            return Some(held.meta.unwrap_or(meta));
        }
        let meta = Meta::look(path).unwrap_or(meta);
        opened.push(Seen::new(path.to_path_buf(), Some(meta)));
        Some(meta)
    }

    /// The request in the file `name`, None for one that is not there or is not a
    /// whole JSON object.
    pub fn request(&mut self, name: &str) -> Option<Arc<Request>> {
        let path = self.review.join(to_os(name));
        let meta = self.look_at(name, &path)?;
        let read = |path: &Path| read_object(path).map(|body| body.map(Request::parse));
        self.keep(&self.cache.requests, fold(name).into_owned(), &path, Some(meta), &read)
    }

    /// The JSON object in the file `name`, None for one that is not there or is
    /// not whole.
    pub fn object(&mut self, name: &str) -> Option<Arc<Value>> {
        let path = self.review.join(to_os(name));
        let meta = self.look_at(name, &path)?;
        let key = fold(name).into_owned();
        let is_notes = self.is_deciding && is_notes_file(name);
        // A notes file that was not whole is read again whatever its time says.
        let is_torn = is_notes && self.cache.objects.lock().get(&key).is_some_and(|held| !holds_notes(&held.value));
        let read = |path: &Path| Ok(read_object(path)?.filter(|body| !is_notes || holds_notes(body)));
        self.keep(&self.cache.objects, key, &path, Some(meta).filter(|_| !is_torn), &read)
    }

    /// The record of the last turn of `session` in the file at `path`, None for one
    /// that is not there or is not whole.
    pub fn turn_record(&mut self, session: &str, path: &Path) -> Option<Arc<Value>> {
        let record = self.keep(&self.cache.turns, session.to_string(), path, None, &read_object);
        if self.cache.turns.len() > TURNS_HELD {
            self.cache.turns.retain(|held| held == session);
        }
        record
    }

    /// Opens the request files on several threads when none was read and they are
    /// many: the first open of a file waits on the system, and a later one does not.
    pub fn open_requests(&self) {
        if !self.cache.requests.is_empty() || self.listing.requests().count() <= MANY_REQUESTS {
            return;
        }
        let paths: Vec<PathBuf> = self.listing.requests().map(|name| self.review.join(to_os(name))).collect();
        let reads = [const { AtomicU64::new(fault::RESTING) }; OPENERS];
        let shared = Arc::new((paths, AtomicUsize::new(0), reads, fault::progress().unwrap_or_default()));
        let start = |own| {
            let (shared, context) = (Arc::clone(&shared), Context::Project(self.vault.to_path_buf()));
            let open = move || {
                let (paths, next, reads, progress) = &*shared;
                while let Some(path) = paths.get(next.fetch_add(1, Relaxed)) {
                    fault::tick_beside(progress, reads, own, false);
                    let _ = fs::read(path);
                }
                fault::tick_beside(progress, reads, own, true);
            };
            fault::spawn("open", STACK, Box::new(move || fault::guard(context, open).unwrap_or_default())).ok()
        };
        let threads: Vec<_> = (0..OPENERS).filter_map(start).collect();
        threads.into_iter().for_each(|thread| drop(thread.join()));
    }

    /// Drops what was read from the files that are gone, and from the pages that no
    /// request names.
    pub fn forget_removed(&mut self) {
        let (listing, cache) = (self.listing, self.cache);
        cache.objects.retain(|name| listing.has(name));
        cache.requests.retain(|name| listing.has(name));
        if !cache.requests.is_replaced.swap(false, Relaxed) || cache.pages.is_empty() {
            return;
        }
        let requests: Vec<Arc<Request>> = cache.requests.lock().values().map(|held| Arc::clone(&held.value)).collect();
        let mut named: Vec<PathBuf> = Vec::new();
        for request in requests {
            let pages = (0..request.files.len()).filter(|&at| request.is_page(at));
            named.extend(pages.filter_map(|at| self.resolve(request.surface, &request.files[at])));
        }
        order::sort(&mut named);
        cache.pages.retain(|path| named.binary_search(path).is_ok());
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

    /// The requests that a review with the stamp `stamp` and the documents `keys`
    /// has to be held against, by the documents they list. The index holds those
    /// after the lowest stamp asked for, so no older request is read for it, and
    /// `for_one` only the documents asked for.
    fn later_index(&mut self, stamp: &[u32], keys: &[Option<OsString>]) -> &HashMap<OsString, Later> {
        let is_for_one = self.is_for_one;
        let is_held = self.later.as_ref().is_some_and(|(floor, index)| {
            floor.as_slice() <= stamp && (!is_for_one || keys.iter().flatten().all(|key| index.contains_key(key)))
        });
        if !is_held {
            let (floor, former) = self.later.take().unwrap_or_else(|| (stamp.to_vec(), HashMap::new()));
            let floor = floor.min(stamp.to_vec());
            let asked = former.into_keys().chain(keys.iter().flatten().cloned()).filter(|_| is_for_one);
            let mut index: HashMap<OsString, Later> = asked.map(|key| (key, Later::default())).collect();
            let listing = self.listing;
            let (any_case, folded) = (self.any_case, fold(REQUEST));
            // The requests of other reviews are no files of the one judged.
            let opened = self.opened.take();
            let requests = listing
                .0
                .iter()
                .filter(|e| if any_case { e.fold.ends_with(folded.as_ref()) } else { e.name.ends_with(REQUEST) });
            for Entry { name, .. } in requests {
                let own = stamp_of(name);
                if own <= floor {
                    continue;
                }
                let was_unknown = std::mem::replace(&mut self.is_unknown, false);
                let request = self.request(name);
                self.is_later_unknown |= std::mem::replace(&mut self.is_unknown, was_unknown);
                let Some(request) = request else {
                    continue;
                };
                for key in self.keys(&request).iter().flatten() {
                    if !is_for_one && !index.contains_key(key) {
                        index.insert(key.clone(), Later::default());
                    }
                    let Some(later) = index.get_mut(key) else {
                        continue;
                    };
                    later.any = std::mem::take(&mut later.any).max(own.clone());
                    if !request.read_only {
                        later.asking = later.asking.take().max(Some(own.clone()));
                    }
                }
            }
            self.opened = opened;
            self.later = Some((floor, index));
        }
        &self.later.get_or_insert_default().1
    }

    /// Whether a request with a later stamp lists one of the documents at
    /// `positions`. A page to read is later only for a page to read.
    pub fn listed_later(&mut self, name: &str, request: &Request, positions: &[usize]) -> bool {
        let keys = self.keys(request);
        let stamp = stamp_of(name);
        self.later_index(&stamp, &keys);
        self.is_later_asked |= self.is_later_unknown;
        let later = self.later_index(&stamp, &keys);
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

    /// Whether the review of the request file `name` waits on the human, as
    /// `list_waiting_reviews` judges it: it passes over a review whose `.closed`
    /// is listed.
    pub fn judge(&mut self, name: &str) -> Judged {
        let mut judged = Judged { waiting: None, pages: Files::new(), ends: None };
        let Some(meta) = self.listing.get(name).filter(|_| !self.listing.lists_or_has(&beside(name, ".closed"))) else {
            return judged;
        };
        let Some(request) = self.request(name) else {
            return judged;
        };
        let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
            return judged;
        };
        self.opened = Some(Files::new());
        self.is_recent = false;
        let waits = self.is_waiting(name, &request);
        let opened = self.opened.take().unwrap_or_default();
        judged.pages.extend(opened.into_iter().filter(|seen| seen.path.parent() != Some(self.review)));
        if waits {
            judged.ends = self.find_end(name, &request);
            let title = read_title(&request, id);
            judged.waiting = Some(Waiting { sent: meta.mtime_ns, id: id.into(), title });
        }
        if self.is_recent || !meta.is_settled() {
            let settled = self.now + STEP;
            judged.ends = Some(judged.ends.map_or(settled, |end| end.min(settled)));
        }
        judged
    }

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

    /// The ids of the answers of the page at `path`, in page order.
    pub fn page_questions(&mut self, path: PathBuf) -> Option<Arc<Vec<String>>> {
        let found = Meta::find(&path);
        if let Some(opened) = &mut self.opened {
            let path = path.clone();
            opened.push(
                found.as_ref().map_or_else(|_| Seen::unread(path.clone()), |meta| Seen::new(path.clone(), *meta)),
            );
        }
        let meta = match found {
            Ok(None) => return None,
            found => found.ok().flatten(),
        };
        let read = |path: &Path| {
            fault::tick();
            let bytes = match fs::read(path) {
                // A folder of that name is no page, now or later.
                Err(error) if is_absence(&error) || path.is_dir() => return Ok(None),
                read => read?,
            };
            let text = String::from_utf8_lossy(&bytes).replace("\r\n", "\n").replace('\r', "\n");
            Ok(Some(list_answer_ids(&text)))
        };
        self.keep(&self.cache.pages, path.clone(), &path, meta, &read)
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
pub fn is_space(c: char) -> bool {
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
        let titles =
            |project: &mut Project| project.read_waiting().unwrap().into_iter().map(|w| w.title).collect::<Vec<_>>();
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

    /// Holds `folder` so that no program can list it; its files open by name.
    #[cfg(windows)]
    pub fn hold_listing(folder: &Path) -> fs::File {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_FLAG_BACKUP_SEMANTICS: u32 = 0x0200_0000;
        fs::OpenOptions::new().read(true).share_mode(0).custom_flags(FILE_FLAG_BACKUP_SEMANTICS).open(folder).unwrap()
    }

    #[cfg(windows)]
    #[test]
    fn a_folder_that_cannot_be_listed_is_an_error_and_one_that_is_gone_is_empty() {
        let vault = make_vault("unlisted");
        let request = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html"}}"#);
        write(&vault, &format!("tmp/review/{ID}{REQUEST}"), &request);
        let mut project = Project::open(&vault);
        let folder = project.review_folder().to_path_buf();
        let held = hold_listing(&folder);
        assert!(project.list_folder().is_err() && project.list_open().is_err());
        assert!(project.read_waiting().is_err() && project.read_rows(1.0, 1).is_err());
        assert!(project.open_page(ID, "0").is_ok(), "the request file says that the review is open");
        assert!(matches!(project.open_page("other", "0"), Err(NoPage::Missing(None))));
        drop(held);
        assert_eq!(project.list_open().unwrap().0.len(), 1);
        fs::remove_dir_all(&folder).unwrap();
        assert!(project.list_open().unwrap().0.is_empty());
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    #[test]
    fn requests_are_listed_in_the_order_python_sorts_them() {
        let vault = make_vault("order");
        for name in ["_x", "ax", "Bx"] {
            write(&vault, &format!("tmp/review/20261223T120000-{name}{REQUEST}"), "{}");
        }
        let listing = Project::open(&vault).list_folder().unwrap();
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
            let listing = project.list_folder().unwrap();
            let mut reader = project.read(&listing);
            let waits = reader.judge(&format!("{ID}{REQUEST}")).waiting.is_some();
            (usize::from(waits), reader.is_whole)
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

    /// Reviews that share documents, asked for in both orders by one reading.
    #[test]
    fn a_reading_for_one_review_finds_the_same_newer_reviews() {
        let vault = make_vault("one");
        let lists = [["a", "b"], ["b", "c"], ["a", "d"], ["b", "e"], ["c", "f"]];
        let name = |at: usize| format!("20261110T09000{at}-abc001{REQUEST}");
        for (at, [first, second]) in lists.iter().enumerate() {
            let files = format!(r#"[{{"file": "specs/{first}.md"}}, {{"file": "specs/{second}.md"}}]"#);
            write(&vault, &format!("tmp/review/{}", name(at)), &format!(r#"{{"surface": "web", "files": {files}}}"#));
        }
        let mut project = Project::open(&vault);
        let listing = project.list_folder().unwrap();
        let find = |reader: &mut Reader, at: usize| {
            let request = reader.request(&name(at)).unwrap();
            (reader.taken_over(&name(at), &request), reader.is_replaced(&name(at), &request))
        };
        let expected = [(vec![true, true], true), (vec![true, true], true)];
        let expected = expected.into_iter().chain((0..3).map(|_| (vec![false, false], false)));
        let expected: Vec<(Vec<bool>, bool)> = expected.collect();
        for order in [vec![0, 1, 2, 3, 4], vec![4, 3, 2, 1, 0], vec![2, 0, 4, 1, 3]] {
            let mut one = project.read(&listing).for_one();
            assert!(order.iter().all(|&at| find(&mut one, at) == expected[at]), "{order:?}");
            let documents = one.later.as_ref().map_or(0, |(_, index)| index.len());
            assert_eq!(documents, 6);
            let mut every = project.read(&listing);
            assert!(order.iter().all(|&at| find(&mut every, at) == expected[at]), "{order:?}");
        }
        let mut one = project.read(&listing).for_one();
        find(&mut one, 0);
        assert_eq!(one.later.map(|(_, index)| index.len()), Some(2), "the documents of one review");
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    #[test]
    fn many_requests_are_all_read_and_the_turns_held_have_a_limit() {
        let vault = make_vault("many");
        let turn = vault.join("turn.json");
        fs::write(&turn, r#"{"at": 1}"#).unwrap();
        for at in 0..MANY_REQUESTS + 8 {
            let text = format!(r#"{{"id": "{ID}", "title": "{at}", "surface": "web", "file": "specs/a.md"}}"#);
            write(&vault, &format!("tmp/review/20261110T0900{at:02}-abc001{REQUEST}"), &text);
        }
        let mut project = Project::open(&vault);
        assert_eq!(project.list_open().unwrap().0.len(), MANY_REQUESTS + 8);
        let listing = project.list_folder().unwrap();
        let mut reader = project.read(&listing);
        for session in 0..=TURNS_HELD {
            assert!(reader.turn_record(&session.to_string(), &turn).is_some());
        }
        assert_eq!(reader.cache.turns.len(), 1);
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_page_is_held_while_a_request_names_it() {
        let vault = make_vault("pages");
        write(&vault, "specs/a.html", PAGE);
        write(&vault, "specs/b.html", PAGE);
        write(&vault, &format!("tmp/review/{ID}.verdict.json"), &format!(r#"{{"id": "{ID}", "verdict": "approved"}}"#));
        let mut project = Project::open(&vault);
        let mut read = |file: &str| {
            let text = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/{file}", "revisable": true}}"#);
            write(&vault, &format!("tmp/review/{ID}{REQUEST}"), &text);
            project.read_waiting().unwrap();
            let pages = project.cache.pages.keys();
            pages.map(|path| path.file_name().unwrap().to_string_lossy().into_owned()).collect::<Vec<_>>()
        };
        assert_eq!(read("a.html"), ["a.html"]);
        assert_eq!(read("b.html"), ["b.html"]);
        assert!(read("longer-name.md").is_empty());
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    /// What one project read of a vault, another one of the vault holds too. A
    /// file is read once in a reading, and again in the next one while its time is
    /// so new that a change may not show.
    #[test]
    fn the_projects_of_one_vault_hold_a_file_once() {
        let vault = make_vault("shared");
        let name = format!("{ID}{REQUEST}");
        let path = vault.join("tmp/review").join(&name);
        write(&vault, &format!("tmp/review/{name}"), &request("Seeds"));
        let read = |project: &mut Project| {
            let listing = project.list_folder().unwrap();
            let mut reader = project.read(&listing);
            let found = reader.request(&name).unwrap();
            assert!(Arc::ptr_eq(&found, &reader.request(&name).unwrap()));
            found
        };
        let (mut one, mut other) = (Project::open(&vault), Project::open(&vault));
        assert!(!Arc::ptr_eq(&read(&mut one), &read(&mut other)), "a file written a moment ago");
        let old = SystemTime::now() - std::time::Duration::from_secs(60);
        fs::OpenOptions::new().write(true).open(&path).unwrap().set_modified(old).unwrap();
        let held = read(&mut one);
        assert!(Arc::ptr_eq(&held, &read(&mut other)));
        one.forget([name.as_str()].into_iter());
        assert!(!Arc::ptr_eq(&held, &read(&mut other)), "a file that is to be read again");
        drop((one, other));
        assert!(Project::open(&vault).cache.requests.is_empty());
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
        let mut read = || {
            let listing = project.list_folder().unwrap();
            let mut reader = project.read(&listing);
            (reader.judge(&format!("{ID}.request.json")).waiting.unwrap().title, reader.is_whole)
        };
        assert!(read().1);
        write(&vault, &name, &request("Seeds, all of them"));
        let held = fs::OpenOptions::new().read(true).share_mode(0).open(vault.join(&name)).unwrap();
        assert_eq!(read(), ("Seeds".to_string(), false));
        drop(held);
        assert_eq!(read(), ("Seeds, all of them".to_string(), true));
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
