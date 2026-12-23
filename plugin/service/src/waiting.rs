//! Which reviews of a vault wait on the human: the rules of
//! `list_waiting_reviews` and `waits_on_human` in Compass's `reviewlib.py`,
//! read from the files of `.compass/tmp/review/`.
//!
//! Every call lists the folder afresh. Parsed files are held between calls and
//! read again when their size or modification time differs.

use std::borrow::Cow;
use std::cell::OnceCell;
use std::collections::{BTreeSet, HashMap, HashSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::rc::Rc;
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{Value, json};

const REVISE_SECONDS: f64 = 24.0 * 3600.0;
const STAMP: usize = 15;
const REQUEST: &str = ".request.json";

#[derive(Clone, Copy, PartialEq)]
struct Meta {
    mtime_ns: u128,
    size: u64,
}

impl Meta {
    fn of(metadata: &fs::Metadata) -> Self {
        let mtime_ns =
            metadata.modified().ok().and_then(|at| at.duration_since(UNIX_EPOCH).ok()).map_or(0, |d| d.as_nanos());
        Self { mtime_ns, size: metadata.len() }
    }

    fn seconds(self) -> f64 {
        self.mtime_ns as f64 / 1e9
    }
}

/// The review folder as one listing: names in order, each with its stamp.
struct Listing(Vec<(String, Meta)>);

impl Listing {
    fn read(folder: &Path) -> Option<Self> {
        let mut entries: Vec<(String, Meta)> = fs::read_dir(folder)
            .ok()?
            .filter_map(Result::ok)
            .filter_map(|entry| {
                let name = entry.file_name().into_string().ok()?;
                Some((name, Meta::of(&entry.metadata().ok()?)))
            })
            .collect();
        entries.sort_unstable_by(|a, b| a.0.cmp(&b.0));
        Some(Self(entries))
    }

    fn get(&self, name: &str) -> Option<Meta> {
        self.0.binary_search_by(|e| e.0.as_str().cmp(name)).ok().map(|i| self.0[i].1)
    }

    fn has(&self, name: &str) -> bool {
        self.get(name).is_some()
    }

    fn starting<'a>(&'a self, prefix: &'a str) -> impl Iterator<Item = &'a str> {
        let from = self.0.partition_point(|e| e.0.as_str() < prefix);
        self.0[from..].iter().map(|e| e.0.as_str()).take_while(move |name| name.starts_with(prefix))
    }

    /// `(n, name)` of each `<prefix><n>.json`, by `n`.
    fn numbered(&self, prefix: &str) -> Vec<(u64, String)> {
        let mut found: Vec<(u64, String)> = self
            .starting(prefix)
            .filter_map(|name| Some((number(name[prefix.len()..].strip_suffix(".json")?)?, name.to_string())))
            .collect();
        found.sort_unstable_by_key(|item| item.0);
        found
    }
}

fn number(digits: &str) -> Option<u64> {
    if digits.bytes().all(|b| b.is_ascii_digit()) { digits.parse().ok() } else { None }
}

#[derive(Clone, Copy)]
enum Surface {
    Web,
    Obsidian,
    VsCode,
}

struct Request {
    id: Option<String>,
    title: Option<String>,
    files: Vec<String>,
    surface: Option<Surface>,
    read_only: bool,
    revisable: bool,
    /// The comparison key of each listed document, held for a surface whose
    /// keys depend on the request and the vault alone.
    keys: OnceCell<Vec<Option<String>>>,
}

impl Request {
    fn parse(body: &Value) -> Self {
        let mut files: Vec<String> = body["files"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|entry| entry.get("file")?.as_str().map(str::to_string))
            .collect();
        if files.is_empty() {
            files.extend(body["file"].as_str().map(str::to_string));
        }
        let surface = match body["surface"].as_str() {
            Some("web") => Some(Surface::Web),
            Some("obsidian") => Some(Surface::Obsidian),
            Some("vscode" | "cursor") => Some(Surface::VsCode),
            _ => None,
        };
        let read_only = body["read_only"] == Value::Bool(true);
        Self {
            id: body["id"].as_str().map(str::to_string),
            title: body["title"].as_str().map(str::to_string),
            files,
            surface,
            read_only,
            revisable: body["revisable"] == Value::Bool(true) || read_only,
            keys: OnceCell::new(),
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
fn read_object(path: &Path) -> Option<Value> {
    let bytes = fs::read(path).ok()?;
    let text = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes);
    let value = serde_json::from_slice::<Value>(text)
        .ok()
        .or_else(|| serde_json::from_str(&strictly_json(std::str::from_utf8(text).ok()?)).ok());
    value.filter(Value::is_object)
}

/// `text` with what Python's reader takes beyond JSON put in JSON's terms: a
/// surrogate escape with no partner reads as the replacement character, and
/// `NaN` and `Infinity` as a number that is not whole.
fn strictly_json(text: &str) -> String {
    let unit = |at: usize| {
        let hex = text.get(at..at + 6)?.strip_prefix("\\u")?;
        u32::from_str_radix(hex, 16).ok()
    };
    let mut out = String::with_capacity(text.len());
    let mut in_string = false;
    let mut at = 0;
    while let Some(c) = text[at..].chars().next() {
        let rest = &text[at..];
        if in_string && c == '\\' {
            let (piece, used) = match unit(at) {
                Some(0xD800..=0xDBFF) if matches!(unit(at + 6), Some(0xDC00..=0xDFFF)) => (&rest[..12], 12),
                Some(0xD800..=0xDFFF) => ("\\ufffd", 6),
                _ => {
                    let used = 1 + rest[1..].chars().next().map_or(0, char::len_utf8);
                    (&rest[..used], used)
                }
            };
            out.push_str(piece);
            at += used;
            continue;
        }
        if !in_string && let Some(word) = ["NaN", "-Infinity", "Infinity"].into_iter().find(|w| rest.starts_with(w)) {
            out.push_str("0.5");
            at += word.len();
            continue;
        }
        in_string ^= c == '"';
        out.push(c);
        at += c.len_utf8();
    }
    out
}

#[derive(Default)]
struct Cache {
    requests: HashMap<String, (Meta, Rc<Request>)>,
    objects: HashMap<String, (Meta, Rc<Value>)>,
    pages: HashMap<PathBuf, (Meta, Rc<Vec<String>>)>,
}

/// One project: its vault and what has been parsed from it.
pub struct Project {
    root: PathBuf,
    vault: PathBuf,
    review: PathBuf,
    cache: Cache,
}

fn plain(path: PathBuf) -> PathBuf {
    match path.to_str().and_then(|text| text.strip_prefix(r"\\?\")) {
        Some(rest) if !rest.starts_with("UNC\\") => PathBuf::from(rest),
        _ => path,
    }
}

impl Project {
    /// The project whose `.compass` folder is `vault`, which may not exist.
    pub fn open(vault: &Path) -> Self {
        let vault = fs::canonicalize(vault).map(plain).unwrap_or_else(|_| vault.to_path_buf());
        let root = vault.parent().map(Path::to_path_buf).unwrap_or_else(|| vault.clone());
        let review = vault.join("tmp").join("review");
        Self { root, vault, review, cache: Cache::default() }
    }

    /// `(id, title)` of each review that waits on the human, newest request first.
    pub fn list_waiting(&mut self) -> Vec<(String, String)> {
        let Some(listing) = Listing::read(&self.review) else {
            return Vec::new();
        };
        let mut call = Call::new(self, &listing);
        let mut found = Vec::new();
        for (name, meta) in &listing.0 {
            let Some(stem) = name.strip_suffix(REQUEST) else {
                continue;
            };
            if listing.has(&format!("{stem}.closed")) {
                continue;
            }
            let Some(request) = call.request(name) else {
                continue;
            };
            let Some(id) = request.id.clone() else {
                continue;
            };
            // With every document answered at once, only a page can still hold a question.
            if listing.has(&format!("{stem}.verdict.json")) && !(0..request.files.len()).any(|i| request.is_page(i)) {
                continue;
            }
            if !call.waits_on_human(stem, &request) {
                continue;
            }
            let title = read_title(&request, &id);
            found.push((meta.mtime_ns, id, title));
        }
        found.sort_unstable_by(|a, b| b.cmp(a));
        call.forget_removed();
        found.into_iter().map(|(_, id, title)| (id, title)).collect()
    }

    /// The waiting list as JSON: `[{"id", "title"}]`.
    pub fn format_waiting(&mut self) -> String {
        let list = self.list_waiting().into_iter().map(|(id, title)| json!({ "id": id, "title": title }));
        Value::Array(list.collect()).to_string()
    }
}

/// A folder of listed documents: where it is, and which of its files are links.
struct Folder {
    real: PathBuf,
    links: HashSet<std::ffi::OsString>,
}

impl Folder {
    fn read(path: &Path) -> Self {
        let real = fs::canonicalize(path).map(plain).unwrap_or_else(|_| path.to_path_buf());
        let links = fs::read_dir(&real)
            .into_iter()
            .flatten()
            .filter_map(Result::ok)
            .filter(|entry| entry.file_type().is_ok_and(|kind| kind.is_symlink()))
            .map(|entry| entry.file_name())
            .collect();
        Self { real, links }
    }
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
    folders: HashMap<PathBuf, Folder>,
    /// For each document key, the newest stamp of a request that asks for an
    /// answer and lists it.
    later: Option<HashMap<String, String>>,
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
            folders: HashMap::new(),
            later: None,
        }
    }

    fn request(&mut self, name: &str) -> Option<Rc<Request>> {
        let meta = self.listing.get(name)?;
        if let Some((held, request)) = self.cache.requests.get(name)
            && *held == meta
        {
            return Some(Rc::clone(request));
        }
        let request = Rc::new(Request::parse(&read_object(&self.review.join(name))?));
        self.cache.requests.insert(name.to_string(), (meta, Rc::clone(&request)));
        Some(request)
    }

    fn object(&mut self, name: &str) -> Option<Rc<Value>> {
        let meta = self.listing.get(name)?;
        if let Some((held, value)) = self.cache.objects.get(name)
            && *held == meta
        {
            return Some(Rc::clone(value));
        }
        let value = Rc::new(read_object(&self.review.join(name))?);
        self.cache.objects.insert(name.to_string(), (meta, Rc::clone(&value)));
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
            .get_or_init(|| self.vault.ancestors().find(|a| a.join(".obsidian").is_dir()).map(Path::to_path_buf))
            .as_deref()
    }

    /// The path of the document `file` for a request naming `surface`; with no
    /// surface, the Markdown editors' answer comes before the browser's. The
    /// browser and VS Code place documents under a folder named `.compass`.
    fn resolve(&self, surface: Option<Surface>, file: &str) -> Option<PathBuf> {
        let named = self.vault.file_name().is_some_and(|name| name == ".compass");
        match surface {
            Some(Surface::Web) => named.then(|| self.vault.join(file)),
            Some(Surface::Obsidian) => self.obsidian_root().map(|root| root.join(file)),
            Some(Surface::VsCode) => named.then(|| self.root.join(file)),
            None => match self.obsidian_root() {
                Some(root) => Some(root.join(file)),
                None => named.then(|| self.root.join(file)),
            },
        }
    }

    /// The form two paths of one document share: `.` and `..` applied, links
    /// followed, and on Windows one case and one separator.
    fn key(&mut self, path: &Path) -> String {
        let mut clean = PathBuf::new();
        for part in path.components() {
            match part {
                Component::CurDir => {}
                Component::ParentDir => {
                    clean.pop();
                }
                other => clean.push(other.as_os_str()),
            }
        }
        if let (Some(parent), Some(name)) = (clean.parent(), clean.file_name()) {
            let folder = self.folders.entry(parent.to_path_buf()).or_insert_with(|| Folder::read(parent));
            let joined = folder.real.join(name);
            clean = if folder.links.contains(name) {
                fs::canonicalize(&joined).map(plain).unwrap_or(joined)
            } else {
                joined
            };
        }
        let text = clean.to_string_lossy();
        if cfg!(windows) { text.to_lowercase() } else { text.into_owned() }
    }

    fn keys<'r>(&mut self, request: &'r Request) -> Cow<'r, [Option<String>]> {
        if let Some(held) = request.keys.get() {
            return Cow::Borrowed(held);
        }
        let keys: Vec<Option<String>> =
            request.files.iter().map(|file| self.resolve(request.surface, file).map(|path| self.key(&path))).collect();
        // Whether a folder holds `.obsidian/` can change while the service runs.
        if matches!(request.surface, Some(Surface::Web | Surface::VsCode)) {
            Cow::Borrowed(request.keys.get_or_init(|| keys))
        } else {
            Cow::Owned(keys)
        }
    }

    // Answers.

    /// Whether `verdict` is a well-formed answer to the request `id`.
    fn valid_verdict(verdict: &Value, id: &str) -> bool {
        let word = |v: &Value| matches!(v.as_str(), Some("approved" | "changes"));
        let list = |key: &str| verdict.get(key).is_none_or(Value::is_array);
        let mark = |entry: &Value| {
            entry.get("file").is_some_and(Value::is_string)
                && entry.get("read").is_some_and(Value::is_boolean)
                && entry.get("note").is_none_or(|n| n.is_null() || n.is_string())
                && entry.get("verdict").is_none_or(word)
        };
        verdict["id"].as_str() == Some(id)
            && word(&verdict["verdict"])
            && list("comments")
            && list("edited")
            && list("files")
            && verdict["files"].as_array().into_iter().flatten().all(mark)
    }

    /// The positions a well-formed partial answer covers, else None.
    fn covered(verdict: &Value, request: &Request) -> Option<Vec<usize>> {
        let entries = verdict.get("files")?.as_array()?;
        if entries.is_empty() || !Self::valid_verdict(verdict, request.id.as_deref()?) {
            return None;
        }
        let mut seen = Vec::with_capacity(entries.len());
        for entry in entries {
            let index = usize::try_from(entry.get("index")?.as_u64()?).ok()?;
            if index >= request.files.len() || seen.contains(&index) {
                return None;
            }
            seen.push(index);
        }
        Some(seen)
    }

    /// `(name, positions)` of each valid `<id>.verdict.<n>.json`, by `n`.
    fn partials(&mut self, stem: &str, request: &Request) -> Vec<(String, Vec<usize>)> {
        let names = self.listing.numbered(&format!("{stem}.verdict."));
        names
            .into_iter()
            .filter_map(|(_, name)| {
                let covered = Self::covered(&*self.object(&name)?, request)?;
                Some((name, covered))
            })
            .collect()
    }

    fn whole_is_valid(&mut self, stem: &str, request: &Request) -> bool {
        let Some(id) = request.id.as_deref() else {
            return false;
        };
        self.object(&format!("{stem}.verdict.json")).is_some_and(|v| Self::valid_verdict(&v, id))
    }

    /// The names of the valid `<id>.revision.<i>.<k>.json` files.
    fn revisions(&mut self, stem: &str, request: &Request, partials: &[(String, Vec<usize>)]) -> Vec<String> {
        let prefix = format!("{stem}.revision.");
        let listing = self.listing;
        let mut names = listing.starting(&prefix).peekable();
        if names.peek().is_none() {
            return Vec::new();
        }
        let mut answered: HashSet<usize> = partials.iter().flat_map(|p| p.1.iter().copied()).collect();
        if self.whole_is_valid(stem, request) {
            answered.extend(0..request.files.len());
        }
        names
            .filter_map(|name| {
                let (index, revision) = name[prefix.len()..].strip_suffix(".json")?.split_once('.')?;
                let index = usize::try_from(number(index)?).ok()?;
                if number(revision)? < 1 || !answered.contains(&index) {
                    return None;
                }
                let covered = Self::covered(&*self.object(name)?, request)?;
                (covered == [index]).then(|| name.to_string())
            })
            .collect()
    }

    /// The answer and revision files that count.
    fn answer_files(&mut self, stem: &str, request: &Request) -> Vec<String> {
        let partials = self.partials(stem, request);
        let revisions = self.revisions(stem, request, &partials);
        let mut files = Vec::new();
        if self.whole_is_valid(stem, request) {
            files.push(format!("{stem}.verdict.json"));
        }
        files.extend(partials.into_iter().map(|p| p.0));
        files.extend(revisions);
        files
    }

    fn written_at(&mut self, name: &str) -> Option<f64> {
        let at = self.object(name).and_then(|v| v["at"].as_str().and_then(parse_iso));
        at.or_else(|| self.listing.get(name).map(Meta::seconds))
    }

    fn taken(&self, answer: &str) -> bool {
        let stem = answer.strip_suffix(".json").unwrap_or(answer);
        self.listing.has(&format!("{stem}.taken"))
    }

    /// The names of the whole `<id>.send.<n>.json` files, by `n`.
    fn sends(&mut self, stem: &str) -> Vec<String> {
        let names = self.listing.numbered(&format!("{stem}.send."));
        names
            .into_iter()
            .filter_map(|(_, name)| {
                let body = self.object(&name)?;
                let whole = |key: &str| body[key].is_i64() || body[key].is_u64();
                (whole("n") && whole("index")).then_some(name)
            })
            .collect()
    }

    fn holds_untaken(&mut self, stem: &str, answers: &[String]) -> bool {
        self.sends(stem).last().is_some_and(|send| !self.taken(send)) || answers.iter().any(|a| !self.taken(a))
    }

    fn moved(&self, stem: &str, request: &Request) -> BTreeSet<usize> {
        (0..request.files.len()).filter(|i| self.listing.has(&format!("{stem}.moved.{i}"))).collect()
    }

    // Newer reviews of the same documents.

    fn later_index(&mut self) -> &HashMap<String, String> {
        if self.later.is_none() {
            let mut index: HashMap<String, String> = HashMap::new();
            let listing = self.listing;
            // Names are in stamp order, so the last insert is the newest.
            for (name, _) in listing.0.iter().filter(|e| e.0.ends_with(REQUEST)) {
                let Some(request) = self.request(name) else {
                    continue;
                };
                if request.read_only {
                    continue;
                }
                let stamp = stamp_of(name);
                for key in self.keys(&request).iter().flatten() {
                    index.insert(key.clone(), stamp.to_string());
                }
            }
            self.later = Some(index);
        }
        self.later.get_or_insert_default()
    }

    /// Whether a request with a later stamp lists one of the documents at
    /// `positions`.
    fn listed_later(&mut self, stem: &str, request: &Request, positions: &[usize]) -> bool {
        let keys = self.keys(request);
        let name = format!("{stem}{REQUEST}");
        let stamp = stamp_of(&name);
        let later = self.later_index();
        positions
            .iter()
            .filter_map(|&i| keys[i].as_ref())
            .any(|key| later.get(key).is_some_and(|newest| newest.as_str() > stamp))
    }

    fn taken_over(&mut self, stem: &str, request: &Request) -> BTreeSet<usize> {
        let mut taken = self.moved(stem, request);
        let all: Vec<usize> = (0..request.files.len()).collect();
        if self.listed_later(stem, request, &all) {
            for &i in &all {
                if self.listed_later(stem, request, &request.unit_positions(i)) {
                    taken.insert(i);
                }
            }
        }
        taken
    }

    // The question itself.

    /// Whether a review that asks for an answer and has no closed marker waits
    /// on the human.
    fn waits_on_human(&mut self, stem: &str, request: &Request) -> bool {
        if request.read_only {
            return false;
        }
        let count = request.files.len();
        if !self.listing.has(&format!("{stem}.verdict.json")) {
            if count <= 1 {
                return true;
            }
            let moved = self.moved(stem, request);
            let answered: HashSet<usize> = self.partials(stem, request).into_iter().flat_map(|p| p.1).collect();
            if (0..count).any(|i| !answered.contains(&i) && !moved.contains(&i)) {
                return true;
            }
        }
        // Every document is answered.
        if !request.revisable {
            return false;
        }
        let all: Vec<usize> = (0..count).collect();
        let answers = self.answer_files(stem, request);
        let newest = answers.iter().filter_map(|name| self.written_at(name)).reduce(f64::max);
        let aged = newest.is_some_and(|at| self.now - at >= REVISE_SECONDS) && !self.holds_untaken(stem, &answers);
        let taken_over = self.taken_over(stem, request);
        if self.listed_later(stem, request, &all) && taken_over.len() == count {
            return false;
        }
        if aged {
            return false;
        }
        let positions: Vec<usize> = all.into_iter().filter(|i| !taken_over.contains(i)).collect();
        self.has_open_question(stem, request, &positions)
    }

    fn page_questions(&mut self, path: PathBuf) -> Option<Rc<Vec<String>>> {
        let meta = Meta::of(&fs::metadata(&path).ok()?);
        if let Some((held, ids)) = self.cache.pages.get(&path)
            && *held == meta
        {
            return Some(Rc::clone(ids));
        }
        let text = String::from_utf8_lossy(&fs::read(&path).ok()?).replace("\r\n", "\n");
        let ids = Rc::new(answer_ids(&text));
        self.cache.pages.insert(path, (meta, Rc::clone(&ids)));
        Some(ids)
    }

    /// Whether a page among `positions` holds a question with no answer in the
    /// document's notes file.
    fn has_open_question(&mut self, stem: &str, request: &Request, positions: &[usize]) -> bool {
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
            let body = self.object(&format!("{stem}.notes.{position}.json"));
            let held = body.as_deref().and_then(|b| b.get("answers"));
            if ids.iter().any(|id| !is_given(held.and_then(|h| h.get(id.as_str())))) {
                return true;
            }
        }
        false
    }
}

fn stamp_of(name: &str) -> &str {
    name.get(..STAMP).unwrap_or(name)
}

fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

fn is_separator(c: char) -> bool {
    c == '/' || (cfg!(windows) && c == '\\')
}

/// The title on one line; a review with none is named by the file name of its
/// first document.
fn read_title(request: &Request, id: &str) -> String {
    let title = match request.title.as_deref() {
        Some(title) if !strip(title).is_empty() => title,
        _ => match request.files.first() {
            Some(file) => file.split(is_separator).rfind(|p| !p.is_empty() && *p != ".").unwrap_or(""),
            None => id,
        },
    };
    title.split(is_space).filter(|w| !w.is_empty()).collect::<Vec<_>>().join(" ")
}

/// Whether a stored answer holds a choice or a text; the choice `other` counts
/// only with the text that explains it.
fn is_given(answer: Option<&Value>) -> bool {
    let Some(answer) = answer.filter(|a| a.is_object()) else {
        return false;
    };
    let written = answer["text"].as_str().is_some_and(|t| !strip(t).is_empty());
    match answer["choice"].as_str().map(strip) {
        Some(choice) if choice.to_lowercase() == "other" => written,
        Some("" | "-") | None => written,
        Some(_) => true,
    }
}

fn is_word(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// The `data-answer-id` of each `<fieldset>` tag of a page.
fn answer_ids(page: &str) -> Vec<String> {
    const OPEN: &str = "<fieldset";
    const ATTRIBUTE: &str = "data-answer-id=\"";
    let bytes = page.as_bytes();
    let mut ids = Vec::new();
    let mut from = 0;
    while let Some(found) = page[from..].find('<') {
        let start = from + found;
        from = start + 1;
        let named = bytes.get(start..start + OPEN.len()).is_some_and(|b| b.eq_ignore_ascii_case(OPEN.as_bytes()));
        if !named || page[start + OPEN.len()..].chars().next().is_some_and(is_word) {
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
            ids.push(unescape(value));
        }
    }
    ids
}

/// HTML character references: numeric ones and the five XML names, which cover
/// every reference `html.escape` writes.
fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at..];
        let decoded = rest.find(';').and_then(|end| {
            let c = match &rest[1..end] {
                "amp" => '&',
                "lt" => '<',
                "gt" => '>',
                "quot" => '"',
                "apos" => '\'',
                name => {
                    let digits = name.strip_prefix('#')?;
                    let code = match digits.strip_prefix(['x', 'X']) {
                        Some(hex) => u32::from_str_radix(hex, 16).ok()?,
                        None => digits.parse().ok()?,
                    };
                    char::from_u32(code)?
                }
            };
            Some((c, end + 1))
        });
        match decoded {
            Some((c, used)) => {
                out.push(c);
                rest = &rest[used..];
            }
            None => {
                out.push('&');
                rest = &rest[1..];
            }
        }
    }
    out.push_str(rest);
    out
}

/// Seconds since the epoch of an ISO 8601 time that names its zone, else None.
fn parse_iso(text: &str) -> Option<f64> {
    fn digits(rest: &mut &str, n: usize) -> Option<i64> {
        let part = rest.get(..n).filter(|p| p.bytes().all(|b| b.is_ascii_digit()))?;
        *rest = &rest[n..];
        part.parse().ok()
    }
    fn skip(rest: &mut &str, c: char) -> bool {
        rest.strip_prefix(c).map(|r| *rest = r).is_some()
    }
    /// `HH[[:]MM[[:]SS[.f]]]` as seconds.
    fn clock(rest: &mut &str) -> Option<f64> {
        let hour = digits(rest, 2).filter(|h| *h < 24)?;
        let mut seconds = (hour * 3600) as f64;
        let colons = rest.starts_with(':');
        for unit in [60.0, 1.0] {
            let colon = skip(rest, ':');
            if !rest.starts_with(|c: char| c.is_ascii_digit()) {
                return (!colon).then_some(seconds);
            }
            if colon != colons {
                return None;
            }
            seconds += digits(rest, 2).filter(|v| *v < 60)? as f64 * unit;
        }
        if skip(rest, '.') || skip(rest, ',') {
            let length = rest.bytes().take_while(u8::is_ascii_digit).count();
            if length == 0 {
                return None;
            }
            seconds += format!("0.{}", &rest[..length]).parse::<f64>().ok()?;
            *rest = &rest[length..];
        }
        Some(seconds)
    }

    let mut rest = text;
    let year = digits(&mut rest, 4)?;
    let dashed = skip(&mut rest, '-');
    let month = digits(&mut rest, 2)?;
    if dashed && !skip(&mut rest, '-') {
        return None;
    }
    let day = digits(&mut rest, 2)?;
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let length = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + i64::from(leap),
        _ => return None,
    };
    if year < 1 || day < 1 || day > length {
        return None;
    }
    let separator = rest.chars().next()?;
    rest = &rest[separator.len_utf8()..];
    let time = clock(&mut rest)?;
    let offset = if skip(&mut rest, 'Z') {
        0.0
    } else {
        let sign = if skip(&mut rest, '+') {
            1.0
        } else if skip(&mut rest, '-') {
            -1.0
        } else {
            return None;
        };
        sign * clock(&mut rest)?
    };
    if !rest.is_empty() {
        return None;
    }
    // Days from 1970-01-01 in the proleptic Gregorian calendar.
    let shifted = if month <= 2 { year - 1 } else { year };
    let era = shifted.div_euclid(400);
    let of_era = shifted - era * 400;
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    let days = era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468;
    Some((days * 86_400) as f64 + time - offset)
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
