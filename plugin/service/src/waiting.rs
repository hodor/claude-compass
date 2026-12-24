//! The state of the reviews of a vault, read from the files of
//! `.compass/tmp/review/`: which wait on the human, by the rules of
//! `list_waiting_reviews` and `waits_on_human` in Compass's `reviewlib.py`, and
//! which are not over and when age ends them, by `has_ended` there and
//! `ReviewIndex.ends` in `reviewindex.py`. `Project::read_rows` gives what the
//! main page shows of them.
//!
//! Files are read as Python reads them, by the modules `pyvalue`, `pytext` and
//! `pypath`.

use std::borrow::Cow;
use std::cell::OnceCell;
use std::cmp::Ordering;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::ffi::OsString;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::fault;
use crate::pypath::{self, Resolver, plain};
use crate::pytext::{is_word, parse_iso, read_number, unescape};
use crate::pyvalue::{self, Value, codes, from_os, to_os};

const REVISE_SECONDS: f64 = 24.0 * 3600.0;
const STAMP: usize = 15;
const REQUEST: &str = ".request.json";
/// How much later than its file's time the time an answer names can be, as
/// where two clocks differ.
const CLOCK_SLACK: f64 = 60.0;

/// The time and size of a file or folder.
#[derive(Clone, Copy, PartialEq)]
pub struct Meta {
    mtime_ns: i128,
    size: u64,
}

/// The longest step in which a file system counts time: a file changed twice
/// within one keeps its time.
const STEP: f64 = 2.0;

/// Whether `error` says that nothing is there to read. A share that does not
/// answer, whose errors Rust gives the same kind, is no such case.
pub fn is_absence(error: &io::Error) -> bool {
    /// `ERROR_BAD_NETPATH` and `ERROR_BAD_NET_NAME`.
    const SILENT: [i32; 2] = [53, 67];
    matches!(error.kind(), io::ErrorKind::NotFound | io::ErrorKind::NotADirectory)
        && !(cfg!(windows) && error.raw_os_error().is_some_and(|code| SILENT.contains(&code)))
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

    /// Whether every later change gives the file another time.
    pub fn is_settled(self) -> bool {
        let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64());
        (now - self.seconds()).abs() > STEP
    }

    /// The time, in seconds since the epoch.
    pub fn seconds(self) -> f64 {
        self.mtime_ns as f64 / 1e9
    }
}

/// The form of a name by which the file system finds a file: Windows and macOS
/// take no notice of case.
fn fold(name: &str) -> Cow<'_, str> {
    if !cfg!(any(windows, target_os = "macos")) {
        return Cow::Borrowed(name);
    }
    let upper = |c: char| {
        let mut mapped = c.to_uppercase();
        match (mapped.next(), mapped.next()) {
            (Some(one), None) => one,
            _ => c,
        }
    };
    Cow::Owned(name.chars().map(upper).collect())
}

struct Entry {
    fold: String,
    name: String,
    /// None for a link that names nothing: a listing holds it, and no path
    /// opens it.
    meta: Option<Meta>,
}

/// The review folder as one listing: each name with its size and time, in the
/// order of the folded names.
#[derive(Default)]
struct Listing(Vec<Entry>);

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
        entries.sort_unstable_by(|a, b| (&a.fold, &a.name).cmp(&(&b.fold, &b.name)));
        Ok(Self(entries))
    }

    /// The entries from the first whose folded name is `fold` or after it.
    fn tail_from(&self, fold: &str) -> &[Entry] {
        &self.0[self.0.partition_point(|e| e.fold.as_str() < fold)..]
    }

    /// The size and time of the file that the path of `name` opens.
    fn get(&self, name: &str) -> Option<Meta> {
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

    fn has(&self, name: &str) -> bool {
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
    fn starting<'a>(&'a self, prefix: &'a str) -> impl Iterator<Item = &'a str> {
        self.entries(prefix).map(|e| e.name.as_str())
    }

    /// `(n, name)` of each `<prefix><n>.json`, by `n`.
    fn numbered(&self, prefix: &str) -> Vec<((usize, String), String)> {
        let mut found: Vec<_> = self
            .starting(prefix)
            .filter_map(|name| Some((read_number(name[prefix.len()..].strip_suffix(".json")?)?, name.to_string())))
            .collect();
        found.sort_by(|a, b| a.0.cmp(&b.0));
        found
    }
}

/// The name of the file `suffix` of the review whose request file is `request`.
fn beside(request: &str, suffix: &str) -> String {
    request.replace(REQUEST, suffix)
}

#[derive(Clone, Copy)]
enum Surface {
    Web,
    Obsidian,
    VsCode,
}

struct Request {
    id: Option<Value>,
    title: Option<String>,
    files: Vec<String>,
    surface: Option<Surface>,
    read_only: bool,
    revisable: bool,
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
            surface,
            read_only,
            revisable: flag("revisable") || read_only,
            keys: OnceLock::new(),
        }
    }

    fn is_page(&self, position: usize) -> bool {
        self.files[position].to_lowercase().ends_with(".html")
    }

    /// The positions answered together with `position`: its own, and those of
    /// the page or record of the same folder and name.
    fn unit_positions(&self, position: usize) -> Vec<usize> {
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
fn read_object(path: &Path) -> io::Result<Option<Value>> {
    fault::tick();
    fault::inject::at_read(path);
    let bytes = match fs::read(path) {
        Err(error) if is_absence(&error) => return Ok(None),
        read => read?,
    };
    let text = std::str::from_utf8(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes));
    Ok(text.ok().and_then(pyvalue::loads).filter(|value| matches!(value, Value::Dict(_))))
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
enum Standing {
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

/// The order of the reviews that are over: the newest answer first.
fn newest_first(a: &Row, b: &Row) -> Ordering {
    let ids = || codes(&b.id).cmp(codes(&a.id));
    b.at.total_cmp(&a.at).then_with(ids).then_with(|| codes(&b.title).cmp(codes(&a.title)))
}

/// Files, each with its time and size from before it was read, None for one
/// that was not there.
type Files = Vec<(PathBuf, Option<Meta>)>;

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
            rows.sort_by(newest_first);
        }
        for (stems, last) in [(&mut self.open, &last.open), (&mut self.over, &last.over)] {
            stems.retain(|stem| !kept.contains(stem));
            stems.extend(last.intersection(&kept).cloned());
        }
        self.answered = self.open.len();
    }
}

/// One project: its vault and what has been parsed from it.
pub struct Project {
    root: PathBuf,
    vault: PathBuf,
    review: PathBuf,
    cache: Cache,
}

impl Project {
    /// The project whose `.compass` folder is `vault`, which may not exist.
    pub fn open(vault: &Path) -> Self {
        fault::tick();
        let vault = fs::canonicalize(vault).map(plain).unwrap_or_else(|_| vault.to_path_buf());
        let root = vault.parent().map(Path::to_path_buf).unwrap_or_else(|| vault.clone());
        let review = vault.join("tmp").join("review");
        Self { root, vault, review, cache: Cache::default() }
    }

    /// `(id, title)` of each review that waits on the human, newest request
    /// first.
    fn list_waiting(&mut self) -> Vec<(String, String)> {
        let listing = Listing::read(&self.review).unwrap_or_default();
        let mut call = Call::new(self, &listing);
        let mut found = Vec::new();
        for Entry { name, meta, .. } in &listing.0 {
            // `list_waiting_reviews` passes over a review whose `.closed` it lists.
            if !name.ends_with(REQUEST) || listing.lists_or_has(&beside(name, ".closed")) {
                continue;
            }
            let Some(meta) = meta else {
                continue;
            };
            let Some(request) = call.request(name) else {
                continue;
            };
            let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                continue;
            };
            if !call.is_waiting(name, &request) {
                continue;
            }
            found.push((meta.mtime_ns, id.to_string(), read_title(&request, id)));
        }
        found.sort_by(|a, b| compare_waiting((a.0, &a.1, &a.2), (b.0, &b.1, &b.2)));
        call.forget_removed();
        found.into_iter().map(|(_, id, title)| (id, title)).collect()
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
        let listing = Listing::read(&self.review)?;
        let mut call = Call::new(self, &listing);
        call.opened = Some(Files::new());
        let now = call.now;
        let mut waiting = Vec::new();
        let mut over: Vec<(f64, &str)> = Vec::new();
        for Entry { name, meta, .. } in &listing.0 {
            let (Some(stem), Some(meta)) = (name.strip_suffix(REQUEST), meta) else {
                continue;
            };
            if !listing.lists_or_has(&beside(name, ".closed")) {
                let Some(request) = call.request(name) else {
                    // One that is still being written, or is held.
                    rows.files.push((call.review.join(to_os(name)), Some(*meta)));
                    call.note_unknown(stem, &mut rows);
                    continue;
                };
                let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                    continue;
                };
                if request.read_only {
                    continue;
                }
                let waits = call.is_waiting(name, &request);
                if waits || matches!(call.standing(name, stem), Standing::Open(_)) {
                    if waits {
                        waiting.push((meta.mtime_ns, id.to_string(), read_title(&request, id), stem));
                    } else {
                        rows.open.insert(stem.to_string());
                    }
                    if request.revisable
                        && call.is_answered(name, &request)
                        && let Some(ends) = call.age(name, &request).0
                    {
                        rows.until = rows.until.min(ends);
                    }
                    rows.files.extend(call.take_opened());
                    call.note_unknown(stem, &mut rows);
                    continue;
                }
                // A later request that is not known cannot open it again.
                call.is_later_asked = false;
                call.note_unknown(stem, &mut rows);
                rows.over.insert(stem.to_string());
            }
            if let Some(written) = call.last_answer_file(name).filter(|at| at + CLOCK_SLACK >= now - window) {
                over.push((written, name));
            }
            call.take_opened();
        }
        rows.answered = rows.open.len();
        waiting.sort_by(|a, b| compare_waiting((a.0, &a.1, &a.2), (b.0, &b.1, &b.2)));
        let row = |(ns, id, title, stem): (i128, String, String, &str)| Row {
            stem: stem.to_string(),
            id,
            title,
            at: ns as f64 / 1e9,
        };
        rows.waiting = waiting.into_iter().map(row).collect();
        over.sort_by(|a, b| b.0.total_cmp(&a.0));
        let mut ended: Vec<(Row, Files)> = Vec::new();
        for (written, name) in over {
            if ended.len() >= most && ended.last().is_some_and(|(last, _)| last.at > written + CLOCK_SLACK) {
                break;
            }
            let request = call.request(name).filter(|request| !request.read_only);
            let stem = name.strip_suffix(REQUEST).unwrap_or(name);
            call.note_unknown(stem, &mut rows);
            let Some(request) = request else {
                continue;
            };
            let Some(id) = request.id.as_ref().and_then(Value::as_str) else {
                continue;
            };
            let answers = call.answer_files(name, &request);
            let at = answers.iter().filter_map(|file| call.written_at(file)).reduce(f64::max);
            let opened = call.take_opened();
            call.note_unknown(stem, &mut rows);
            if at.is_none() {
                // An answer that is still being written.
                rows.files.extend(opened);
                continue;
            }
            if let Some(at) = at.filter(|at| now - at <= window) {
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
        rows.is_whole = call.is_whole;
        call.forget_removed();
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
    pub fn format_waiting(&mut self) -> String {
        format_list(&self.list_waiting(), |out, (id, title)| {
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
        let listing = Listing::read(&self.review).unwrap_or_default();
        let mut call = Call::new(self, &listing);
        call.any_case = cfg!(windows);
        let mut found = Vec::new();
        let mut last_aged: Option<f64> = None;
        for Entry { name, .. } in &listing.0 {
            let Some(stem) = name.strip_suffix(REQUEST) else {
                continue;
            };
            match call.standing(name, stem) {
                Standing::Open(ends) => found.push((stem.to_string(), ends)),
                Standing::Aged(at) => last_aged = Some(last_aged.map_or(at, |last| last.max(at))),
                Standing::Over => {}
            }
        }
        call.forget_removed();
        (found, last_aged)
    }

    /// The folder of the page at `position` of the review `id`, a review that is
    /// not over; None when the request names no surface that places its
    /// documents.
    pub fn open_page(&mut self, id: &str, position: &str) -> Result<Option<PathBuf>, NoPage> {
        let listing = Listing::read(&self.review).map_err(|_| NoPage::Unknown)?;
        let mut call = Call::new(self, &listing);
        call.any_case = cfg!(windows);
        let name = format!("{id}{REQUEST}");
        let request = call
            .request(&name)
            .filter(|request| request.id.as_ref().and_then(Value::as_str) == Some(id))
            .ok_or(NoPage::Unknown)?;
        if !matches!(call.standing(&name, id), Standing::Open(_)) {
            return Err(NoPage::Over);
        }
        if !(1..=6).contains(&position.len()) || !position.bytes().all(|byte| byte.is_ascii_digit()) {
            return Err(NoPage::NotANumber);
        }
        let position: usize = position.parse().map_err(|_| NoPage::NotANumber)?;
        if position >= request.files.len() || !request.is_page(position) {
            return Err(NoPage::NotListed);
        }
        let document = request.surface.and_then(|surface| call.resolve(Some(surface), &request.files[position]));
        Ok(document.and_then(|path| call.resolver.real(&path).parent().map(Path::to_path_buf)))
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

/// The order of two waiting reviews, each `(time, id, title)`: the newest request
/// first.
fn compare_waiting(a: (i128, &str, &str), b: (i128, &str, &str)) -> Ordering {
    b.0.cmp(&a.0).then_with(|| codes(b.1).cmp(codes(a.1))).then_with(|| codes(b.2).cmp(codes(a.2)))
}

/// `items` as a JSON array, each written by `write`.
fn format_list<T>(items: &[T], write: impl Fn(&mut String, &T)) -> String {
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
struct Call<'a> {
    root: &'a Path,
    vault: &'a Path,
    review: &'a Path,
    cache: &'a mut Cache,
    listing: &'a Listing,
    now: f64,
    obsidian: OnceCell<Option<PathBuf>>,
    resolver: Resolver,
    /// Whether a later request's file may end in any case on Windows, as the
    /// glob of `has_ended` finds it; `list_waiting_reviews` searches a listing
    /// by the exact name.
    any_case: bool,
    /// The requests after a stamp, by the documents they list, with that stamp.
    later: Option<(Vec<u32>, HashMap<OsString, Later>)>,
    /// The answers, notes and pages looked at, where they are asked for.
    opened: Option<Files>,
    /// Whether every file asked for could be read.
    is_whole: bool,
    /// Whether one that could not be was not read before either, since the last
    /// `note_unknown`.
    is_unknown: bool,
    /// Whether `later` lacks a request for that reason.
    is_later_unknown: bool,
    /// Whether the later requests were asked for with one of them lacking, since
    /// the last `note_unknown`.
    is_later_asked: bool,
}

/// The newest stamps of the requests that list one document.
#[derive(Default)]
struct Later {
    /// Of a request that asks for an answer.
    asking: Option<Vec<u32>>,
    /// Of any request, a page to read included.
    any: Vec<u32>,
}

impl<'a> Call<'a> {
    fn new(project: &'a mut Project, listing: &'a Listing) -> Self {
        Self {
            root: &project.root,
            vault: &project.vault,
            review: &project.review,
            cache: &mut project.cache,
            listing,
            now: SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |d| d.as_secs_f64()),
            obsidian: OnceCell::new(),
            resolver: Resolver::default(),
            any_case: false,
            later: None,
            opened: None,
            is_whole: true,
            is_unknown: false,
            is_later_unknown: false,
            is_later_asked: false,
        }
    }

    /// Takes a file that could not be read, which counts as `held`, what it held
    /// when it was read before.
    fn note_unread<T>(&mut self, held: Option<T>) -> Option<T> {
        self.is_whole = false;
        self.is_unknown |= held.is_none();
        held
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

    /// The request in the file `name`, None for one that is not there or is not a
    /// whole JSON object. While another process keeps the file from being read,
    /// it is the request as it was read before.
    fn request(&mut self, name: &str) -> Option<Arc<Request>> {
        let meta = self.listing.get(name)?;
        let held = self.cache.requests.get(name);
        if let Some((_, request)) = held.filter(|(held, _)| *held == meta) {
            return Some(Arc::clone(request));
        }
        let held = held.map(|(_, request)| Arc::clone(request));
        let is_settled = meta.is_settled();
        let Ok(body) = read_object(&self.review.join(to_os(name))) else {
            return self.note_unread(held);
        };
        let request = Arc::new(Request::parse(body?));
        if is_settled {
            self.cache.requests.insert(name.to_string(), (meta, Arc::clone(&request)));
        }
        Some(request)
    }

    /// The JSON object in the file `name`, None for one that is not there or is
    /// not whole. A file that is kept from being read counts as it was read before.
    fn object(&mut self, name: &str) -> Option<Arc<Value>> {
        let mut meta = self.listing.get(name)?;
        let path = self.review.join(to_os(name));
        if let Some(opened) = &mut self.opened {
            // By the file itself, whose entry in the listing can be older.
            meta = match opened.iter().find(|(held, _)| *held == path) {
                Some((_, held)) => held.unwrap_or(meta),
                None => {
                    let meta = Meta::look(&path).unwrap_or(meta);
                    opened.push((path.clone(), Some(meta)));
                    meta
                }
            };
        }
        let held = self.cache.objects.get(name);
        if let Some((_, value)) = held.filter(|(held, _)| *held == meta) {
            return Some(Arc::clone(value));
        }
        let held = held.map(|(_, value)| Arc::clone(value));
        let is_settled = meta.is_settled();
        let Ok(value) = read_object(&path) else {
            return self.note_unread(held);
        };
        let value = Arc::new(value?);
        if is_settled {
            self.cache.objects.insert(name.to_string(), (meta, Arc::clone(&value)));
        }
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
    fn resolve(&self, surface: Option<Surface>, file: &str) -> Option<PathBuf> {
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
    fn keys<'r>(&mut self, request: &'r Request) -> Cow<'r, [Option<OsString>]> {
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
        let word = |v: &Value| matches!(v.as_str(), Some("approved" | "changes"));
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

    /// `(n, positions)` of each valid `<id>.verdict.<n>.json`, by `n`.
    fn partials(&mut self, name: &str, request: &Request) -> Vec<(String, Vec<usize>)> {
        let found = self.listing.numbered(&beside(name, ".verdict."));
        found
            .into_iter()
            .filter_map(|((_, n), file)| {
                let covered = Self::covered(&*self.object(&file)?, request)?;
                Some((if n.is_empty() { "0".to_string() } else { n }, covered))
            })
            .collect()
    }

    fn whole_is_valid(&mut self, name: &str, request: &Request) -> bool {
        self.object(&beside(name, ".verdict.json")).is_some_and(|v| Self::valid_verdict(&v, request))
    }

    /// The names of the valid `<id>.revision.<i>.<k>.json` files.
    fn revisions(&mut self, name: &str, request: &Request, partials: &[(String, Vec<usize>)]) -> Vec<String> {
        let prefix = beside(name, ".revision.");
        let listing = self.listing;
        let mut names = listing.starting(&prefix).peekable();
        if names.peek().is_none() {
            return Vec::new();
        }
        let mut answered: HashSet<usize> = partials.iter().flat_map(|p| p.1.iter().copied()).collect();
        if self.whole_is_valid(name, request) {
            answered.extend(0..request.files.len());
        }
        names
            .filter_map(|file| {
                let (index, revision) = file[prefix.len()..].strip_suffix(".json")?.split_once('.')?;
                let index: usize = match read_number(index)? {
                    (0, _) => 0,
                    (_, digits) => digits.parse().ok()?,
                };
                // A revision is numbered from 1.
                if read_number(revision)?.0 == 0 || !answered.contains(&index) {
                    return None;
                }
                let covered = Self::covered(&*self.object(file)?, request)?;
                (covered == [index]).then(|| file.to_string())
            })
            .collect()
    }

    /// The answer and revision files that count; a part answer is named by its
    /// number.
    fn answer_files(&mut self, name: &str, request: &Request) -> Vec<String> {
        let partials = self.partials(name, request);
        let revisions = self.revisions(name, request, &partials);
        let mut files = Vec::new();
        if self.whole_is_valid(name, request) {
            files.push(beside(name, ".verdict.json"));
        }
        files.extend(partials.into_iter().map(|p| beside(name, &format!(".verdict.{}.json", p.0))));
        files.extend(revisions);
        files
    }

    fn written_at(&mut self, name: &str) -> Option<f64> {
        let at = self.object(name).and_then(|v| v.get("at")?.as_str().and_then(parse_iso));
        at.or_else(|| self.listing.get(name).map(Meta::seconds))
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

    fn taken(&self, answer: &str) -> bool {
        let stem = answer.strip_suffix(".json").unwrap_or(answer);
        self.listing.has(&format!("{stem}.taken"))
    }

    /// The names of the whole `<id>.send.<n>.json` files, by `n`.
    fn sends(&mut self, name: &str) -> Vec<String> {
        let found = self.listing.numbered(&beside(name, ".send."));
        found
            .into_iter()
            .filter_map(|(_, file)| {
                let body = self.object(&file)?;
                let whole = |key: &str| body.get(key).is_some_and(Value::is_int);
                (whole("n") && whole("index")).then_some(file)
            })
            .collect()
    }

    fn holds_untaken(&mut self, name: &str, answers: &[String]) -> bool {
        self.sends(name).last().is_some_and(|send| !self.taken(send)) || answers.iter().any(|a| !self.taken(a))
    }

    /// Whether the review is answered: it has a whole answer file, it is a page
    /// to read, or its part answers and moves cover its two or more documents.
    fn is_answered(&mut self, name: &str, request: &Request) -> bool {
        let count = request.files.len();
        if request.read_only || self.listing.has(&beside(name, ".verdict.json")) {
            return true;
        }
        if count <= 1 {
            return false;
        }
        let moved = self.moved(name, request);
        let answered: HashSet<usize> = self.partials(name, request).into_iter().flat_map(|p| p.1).collect();
        (0..count).all(|i| answered.contains(&i) || moved.contains(&i))
    }

    /// `(ends, aged)` of an answered, revisable review. Its window starts at its
    /// newest answer or revision, and for a page to read when its request was
    /// written. `aged` once the window has passed with every answer and send
    /// taken; `ends` is when it passes, None while one is untaken or when the
    /// window has no start.
    fn age(&mut self, name: &str, request: &Request) -> (Option<f64>, bool) {
        let answers = self.answer_files(name, request);
        let start = if request.read_only {
            self.listing.get(name).map(Meta::seconds)
        } else {
            answers.iter().filter_map(|file| self.written_at(file)).reduce(f64::max)
        };
        if self.holds_untaken(name, &answers) {
            return (None, false);
        }
        (start.map(|at| at + REVISE_SECONDS), start.is_some_and(|at| self.now - at >= REVISE_SECONDS))
    }

    /// Whether `ReviewIndex` gives the open review `stem` its end time: it
    /// files a review under the name up to the first dot, and times a page to
    /// read and a review with an answer file.
    fn is_timed(&self, stem: &str, request: &Request) -> bool {
        let answer = |part: &str| self.listing.starting(&format!("{stem}{part}")).any(|file| file.ends_with(".json"));
        !stem.is_empty()
            && stem != "serve"
            && !stem.contains('.')
            && (request.read_only || answer(".verdict.") || answer(".revision."))
    }

    fn moved(&self, name: &str, request: &Request) -> BTreeSet<usize> {
        (0..request.files.len()).filter(|i| self.listing.has(&beside(name, &format!(".moved.{i}")))).collect()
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
                let was_unknown = std::mem::replace(&mut self.is_unknown, false);
                let request = self.request(name);
                self.is_later_unknown |= std::mem::replace(&mut self.is_unknown, was_unknown);
                let Some(request) = request else {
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
    fn listed_later(&mut self, name: &str, request: &Request, positions: &[usize]) -> bool {
        let keys = self.keys(request);
        let stamp = stamp_of(name);
        self.later_index(&stamp);
        self.is_later_asked |= self.is_later_unknown;
        let later = self.later_index(&stamp);
        positions.iter().filter_map(|&i| keys[i].as_ref()).filter_map(|key| later.get(key)).any(|held| {
            let newest = if request.read_only { Some(&held.any) } else { held.asking.as_ref() };
            newest.is_some_and(|newest| *newest > stamp)
        })
    }

    fn taken_over(&mut self, name: &str, request: &Request) -> BTreeSet<usize> {
        let mut taken = self.moved(name, request);
        let all: Vec<usize> = (0..request.files.len()).collect();
        if self.listed_later(name, request, &all) {
            for &i in &all {
                if self.listed_later(name, request, &request.unit_positions(i)) {
                    taken.insert(i);
                }
            }
        }
        taken
    }

    /// Whether later requests list the review's documents and newer reviews
    /// hold every one of them; a later listing of any of its documents replaces
    /// a page to read.
    fn is_replaced(&mut self, name: &str, request: &Request) -> bool {
        let all: Vec<usize> = (0..request.files.len()).collect();
        self.listed_later(name, request, &all)
            && (request.read_only || self.taken_over(name, request).len() == request.files.len())
    }

    /// Where the review of the request file `name`, whose name before
    /// `.request.json` is `stem`, stands.
    fn standing(&mut self, name: &str, stem: &str) -> Standing {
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

    /// Whether a review that asks for an answer and has no closed marker waits
    /// on the human.
    fn waits_on_human(&mut self, name: &str, request: &Request) -> bool {
        if request.read_only {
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
        let all = 0..request.files.len();
        let positions: Vec<usize> = all.filter(|i| !taken_over.contains(i)).collect();
        self.has_open_question(name, request, &positions)
    }

    fn page_questions(&mut self, path: PathBuf) -> Option<Arc<Vec<String>>> {
        let held = self.cache.pages.get(&path);
        let Ok(meta) = Meta::find(&path) else {
            let held = held.map(|(_, ids)| Arc::clone(ids));
            return self.note_unread(held);
        };
        if let Some(opened) = &mut self.opened {
            opened.push((path.clone(), meta));
        }
        let meta = meta?;
        let is_settled = meta.is_settled();
        if let Some((_, ids)) = held.filter(|(held, _)| *held == meta) {
            return Some(Arc::clone(ids));
        }
        let held = held.map(|(_, ids)| Arc::clone(ids));
        fault::tick();
        let Ok(bytes) = fs::read(&path) else {
            // A folder of that name is no page, now or later.
            return if path.is_dir() { None } else { self.note_unread(held) };
        };
        let text = String::from_utf8_lossy(&bytes).replace("\r\n", "\n").replace('\r', "\n");
        let ids = Arc::new(answer_ids(&text));
        if is_settled {
            self.cache.pages.insert(path, (meta, Arc::clone(&ids)));
        }
        Some(ids)
    }

    /// Whether a page among `positions` holds a question with no answer in the
    /// document's notes file.
    fn has_open_question(&mut self, name: &str, request: &Request, positions: &[usize]) -> bool {
        // Every listed document needs a place, under a surface the request names.
        if request.surface.is_none() || request.files.is_empty() || self.keys(request).iter().any(Option::is_none) {
            return false;
        }
        for &position in positions {
            if !request.is_page(position) {
                continue;
            }
            let Some(path) = self.resolve(request.surface, &request.files[position]) else {
                continue;
            };
            let Some(ids) = self.page_questions(path) else {
                continue;
            };
            let body = self.object(&beside(name, &format!(".notes.{position}.json")));
            let held = body.as_deref().and_then(|b| b.get("answers"));
            if ids.iter().any(|id| !is_given(held.and_then(|h| h.get(id.as_str())))) {
                return true;
            }
        }
        false
    }
}

/// The code points that begin a request file's name, which order two requests.
fn stamp_of(name: &str) -> Vec<u32> {
    codes(name).take(STAMP).collect()
}

fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

/// The title on one line; a review with none is named by the file name of its
/// first document.
fn read_title(request: &Request, id: &str) -> String {
    let title = match request.title.as_deref() {
        Some(title) if !strip(title).is_empty() => title,
        _ => match request.files.first() {
            Some(file) => pypath::name(file),
            None => id,
        },
    };
    title.split(is_space).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ")
}

/// Whether a stored answer holds a choice or a text; the choice `other` counts
/// only with the text that explains it.
fn is_given(answer: Option<&Value>) -> bool {
    let Some(answer) = answer.filter(|a| matches!(a, Value::Dict(_))) else {
        return false;
    };
    let written = answer.get("text").and_then(Value::as_str).is_some_and(|t| !strip(t).is_empty());
    match answer.get("choice").and_then(Value::as_str).map(strip) {
        Some(choice) if choice.to_lowercase() == "other" => written,
        Some("" | "-") | None => written,
        Some(_) => true,
    }
}

/// The length of the `<fieldset` that starts `text`, matched as Python's
/// `re.I` matches it: the dotted and dotless `i` and the long `s` are letters
/// of it.
fn match_fieldset(text: &str) -> Option<usize> {
    let mut chars = text.chars();
    let matched = "<fieldset".chars().all(|wanted| {
        chars.next().is_some_and(|c| {
            c.eq_ignore_ascii_case(&wanted)
                || (wanted == 'i' && matches!(c, '\u{130}' | '\u{131}'))
                || (wanted == 's' && c == '\u{17f}')
        })
    });
    matched.then(|| text.len() - chars.as_str().len())
}

/// The `data-answer-id` of each `<fieldset>` tag of a page.
fn answer_ids(page: &str) -> Vec<String> {
    const ATTRIBUTE: &str = "data-answer-id=\"";
    let mut ids = Vec::new();
    let mut from = 0;
    while let Some(found) = page[from..].find('<') {
        let start = from + found;
        from = start + 1;
        let Some(length) = match_fieldset(&page[start..]) else {
            continue;
        };
        if page[start + length..].chars().next().is_some_and(is_word) {
            continue;
        }
        let Some(end) = page[start..].find('>') else {
            break;
        };
        let tag = &page[start..=start + end];
        from = start + end + 1;
        let value = tag.match_indices(ATTRIBUTE).find_map(|(at, _)| {
            if tag[..at].chars().next_back().is_some_and(is_word) {
                return None;
            }
            let rest = &tag[at + ATTRIBUTE.len()..];
            rest.find('"').map(|close| &rest[..close])
        });
        if let Some(value) = value.filter(|v| !strip(v).is_empty()) {
            ids.push(pyvalue::hold(unescape(value)));
        }
    }
    ids
}

#[cfg(test)]
mod tests {
    use super::*;

    const PAGE: &str = "<fieldset data-answer-id=\"q1\"></fieldset>";
    const ID: &str = "20261110T090000-abc001";

    fn make_vault(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("crs-waiting-{name}-{}", std::process::id()));
        let vault = folder.join(".compass");
        fs::create_dir_all(vault.join("tmp").join("review")).unwrap();
        fs::create_dir_all(vault.join("specs")).unwrap();
        vault
    }

    fn write(vault: &Path, name: &str, text: &str) {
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
        let titles = |project: &mut Project| project.list_waiting().into_iter().map(|w| w.1).collect::<Vec<_>>();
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
}
