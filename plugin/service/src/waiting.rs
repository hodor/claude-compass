//! The state of the reviews of a vault, read from the files of
//! `.compass/tmp/review/`: which wait on the human, by the rules of
//! `list_waiting_reviews` and `waits_on_human` in Compass's `reviewlib.py`, and
//! which are not over and when age ends them, by `has_ended` there and
//! `ReviewIndex.ends` in `reviewindex.py`.
//!
//! Files are read as Python reads them: JSON as `json.loads` takes it, times as
//! `datetime.fromisoformat` does, page text with universal newlines and
//! `html.unescape`.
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

use serde::de::IgnoredAny;
use serde_json::{Value, json};

use crate::entities::NAMED;

const REVISE_SECONDS: f64 = 24.0 * 3600.0;
const STAMP: usize = 15;
const REQUEST: &str = ".request.json";
/// The character that stands for the surrogate `U+D800` while a text is held;
/// the surrogate `U+D800 + n` is held as `LONE + n`.
const LONE: u32 = 0x10_F800;
/// The nesting at which a container is read as `0`: deeper than any value a
/// review file is asked for, and within what `serde_json` reads.
const DEPTH: usize = 32;
/// A number that is not whole, set off by spaces so that it joins no token
/// beside it.
const NOT_WHOLE: &str = " 0.5 ";
/// What the numeric references `&#128;` to `&#159;` stand for: the characters
/// windows-1252 has at those bytes, and the control character where it has none.
const WINDOWS_1252: [char; 32] = [
    '\u{20ac}', '\u{81}', '\u{201a}', '\u{192}', '\u{201e}', '\u{2026}', '\u{2020}', '\u{2021}', '\u{2c6}', '\u{2030}',
    '\u{160}', '\u{2039}', '\u{152}', '\u{8d}', '\u{17d}', '\u{8f}', '\u{90}', '\u{2018}', '\u{2019}', '\u{201c}',
    '\u{201d}', '\u{2022}', '\u{2013}', '\u{2014}', '\u{2dc}', '\u{2122}', '\u{161}', '\u{203a}', '\u{153}', '\u{9d}',
    '\u{17e}', '\u{178}',
];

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
    /// The `id` member, null when there is none.
    id: Value,
    title: Option<String>,
    files: Vec<String>,
    surface: Option<Surface>,
    read_only: bool,
    revisable: bool,
    /// Whether the file holds a surrogate escape with no partner.
    lone: bool,
    /// The comparison key of each listed document, held for a surface whose
    /// keys depend on the request and the vault alone.
    keys: OnceCell<Vec<Option<String>>>,
}

impl Request {
    fn parse(body: &Value, lone: bool) -> Self {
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
            id: body["id"].clone(),
            title: body["title"].as_str().map(str::to_string),
            files,
            surface,
            read_only,
            revisable: body["revisable"] == Value::Bool(true) || read_only,
            lone,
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

/// The parsed object at `path`, or None when absent or not a whole JSON object,
/// and whether it holds a surrogate escape with no partner.
fn read_object(path: &Path) -> Option<(Value, bool)> {
    let bytes = fs::read(path).ok()?;
    let text = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes);
    // `serde_json` reads `-0` as a float, where Python reads the integer 0.
    let direct = if text.windows(2).any(|w| w == b"-0") { None } else { serde_json::from_slice::<Value>(text).ok() };
    let (value, lone) = match direct {
        Some(value) => (value, false),
        None => {
            let (plain, lone) = put_in_serde_terms(std::str::from_utf8(text).ok()?);
            (serde_json::from_str(&flatten(plain)).ok()?, lone)
        }
    };
    value.is_object().then_some((value, lone))
}

/// `text` with what Python's reader takes written as `serde_json` reads it the
/// same: `-0` as `0`; `NaN`, `Infinity` and a number past a double's range as a
/// number that is not whole; a surrogate escape with no partner as its stand-in
/// character. True with it when there was such an escape.
fn put_in_serde_terms(text: &str) -> (String, bool) {
    let unit = |at: usize| {
        let hex = text.get(at..at + 6)?.strip_prefix("\\u")?;
        u32::from_str_radix(hex, 16).ok()
    };
    let mut out = String::with_capacity(text.len());
    let mut lone = false;
    let mut in_string = false;
    let mut at = 0;
    while let Some(c) = text[at..].chars().next() {
        let rest = &text[at..];
        if in_string && c == '\\' {
            let used = match unit(at) {
                Some(0xD800..=0xDBFF) if matches!(unit(at + 6), Some(0xDC00..=0xDFFF)) => 12,
                Some(surrogate @ 0xD800..=0xDFFF) => {
                    lone = true;
                    out.extend(char::from_u32(LONE + surrogate - 0xD800));
                    at += 6;
                    continue;
                }
                _ => 1 + rest[1..].chars().next().map_or(0, char::len_utf8),
            };
            out.push_str(&rest[..used]);
            at += used;
            continue;
        }
        if !in_string {
            let word = ["NaN", "-Infinity", "Infinity"].into_iter().find(|w| rest.starts_with(w));
            if let Some(word) = word {
                out.push_str(NOT_WHOLE);
                at += word.len();
                continue;
            }
            if c == '-' || c.is_ascii_digit() {
                let length = rest.bytes().take_while(|b| b"+-.eE0123456789".contains(b)).count();
                let number = &rest[..length];
                out.push_str(match number {
                    "-0" => "0",
                    _ if number.parse::<f64>().is_ok_and(f64::is_infinite)
                        && serde_json::from_str::<IgnoredAny>(number).is_ok() =>
                    {
                        NOT_WHOLE
                    }
                    _ => number,
                });
                at += length;
                continue;
            }
        }
        in_string ^= c == '"';
        out.push(c);
        at += c.len_utf8();
    }
    (out, lone)
}

/// `text` with each whole JSON array or object that opens `DEPTH` levels down
/// written as `0`. `serde_json` checks such a container without recursion.
fn flatten(text: String) -> String {
    let mut out = String::with_capacity(text.len());
    let (mut depth, mut from, mut deep) = (0_usize, 0, 0);
    let (mut in_string, mut escaped) = (false, false);
    for (at, byte) in text.bytes().enumerate() {
        if in_string {
            in_string = escaped || byte != b'"';
            escaped = !escaped && byte == b'\\';
            continue;
        }
        match byte {
            b'"' => in_string = true,
            b'[' | b'{' => {
                if depth == DEPTH {
                    deep = at;
                }
                depth += 1;
            }
            b']' | b'}' => {
                depth = depth.saturating_sub(1);
                if depth == DEPTH && serde_json::from_str::<IgnoredAny>(&text[deep..=at]).is_ok() {
                    out.push_str(&text[from..deep]);
                    out.push_str(" 0 ");
                    from = at + 1;
                }
            }
            _ => {}
        }
    }
    out.push_str(&text[from..]);
    out
}

/// `json` with each stand-in character written as the escape of its surrogate.
fn restore_surrogates(json: &str) -> String {
    let mut out = String::with_capacity(json.len());
    for c in json.chars() {
        match u32::from(c).checked_sub(LONE) {
            Some(n) => out.push_str(&format!("\\u{:04x}", 0xD800 + n)),
            None => out.push(c),
        }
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

    /// `(id, title, lone)` of each review that waits on the human, newest
    /// request first; `lone` when its request holds a lone surrogate.
    fn list_waiting(&mut self) -> Vec<(String, String, bool)> {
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
            let Some(id) = request.id.as_str().map(str::to_string) else {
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
            found.push((meta.mtime_ns, id, title, request.lone));
        }
        found.sort_unstable_by(|a, b| b.cmp(a));
        call.forget_removed();
        found.into_iter().map(|(_, id, title, lone)| (id, title, lone)).collect()
    }

    /// The waiting list as JSON: `[{"id", "title"}]`.
    pub fn format_waiting(&mut self) -> String {
        let list = self.list_waiting().into_iter().map(|(id, title, lone)| {
            let entry = json!({ "id": id, "title": title }).to_string();
            if lone { restore_surrogates(&entry) } else { entry }
        });
        format!("[{}]", list.collect::<Vec<_>>().join(","))
    }

    /// `(id, ends)` of each request file whose review is not over: `id` is the
    /// file's name without `.request.json`, and `ends` the time age ends the
    /// review, in seconds since the epoch, None when it does not. A request
    /// that cannot be read yet is not over.
    fn list_open(&mut self) -> Vec<(String, Option<f64>)> {
        let Some(listing) = Listing::read(&self.review) else {
            return Vec::new();
        };
        let mut call = Call::new(self, &listing);
        let mut found = Vec::new();
        for (name, _) in &listing.0 {
            let Some(stem) = name.strip_suffix(REQUEST) else {
                continue;
            };
            if listing.has(&format!("{stem}.closed")) {
                continue;
            }
            let ends = match call.request(name) {
                Some(request) if call.is_answered(stem, &request) => {
                    if !request.revisable {
                        continue;
                    }
                    let (ends, aged) = call.age(stem, &request);
                    if aged || call.is_replaced(stem, &request) {
                        continue;
                    }
                    ends
                }
                _ => None,
            };
            found.push((stem.to_string(), ends));
        }
        call.forget_removed();
        found
    }

    /// The reviews that are not over as JSON: `[{"id", "ends"}]`.
    pub fn format_open(&mut self) -> String {
        let list = self.list_open().into_iter().map(|(id, ends)| json!({ "id": id, "ends": ends }));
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
    later: Option<HashMap<String, Later>>,
}

/// The newest stamps of the requests that list one document.
#[derive(Default)]
struct Later {
    /// Of a request that asks for an answer.
    asking: Option<String>,
    /// Of any request, a page to read included.
    any: String,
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
        let (body, lone) = read_object(&self.review.join(name))?;
        let request = Rc::new(Request::parse(&body, lone));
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
        let value = Rc::new(read_object(&self.review.join(name))?.0);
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
    fn valid_verdict(verdict: &Value, id: &Value) -> bool {
        let word = |v: &Value| matches!(v.as_str(), Some("approved" | "changes"));
        let list = |key: &str| verdict.get(key).is_none_or(Value::is_array);
        let mark = |entry: &Value| {
            entry.get("file").is_some_and(Value::is_string)
                && entry.get("read").is_some_and(Value::is_boolean)
                && entry.get("note").is_none_or(|n| n.is_null() || n.is_string())
                && entry.get("verdict").is_none_or(word)
        };
        verdict.get("id") == Some(id)
            && word(&verdict["verdict"])
            && list("comments")
            && list("edited")
            && list("files")
            && verdict["files"].as_array().into_iter().flatten().all(mark)
    }

    /// The positions a well-formed partial answer covers, else None.
    fn covered(verdict: &Value, request: &Request) -> Option<Vec<usize>> {
        let entries = verdict.get("files")?.as_array()?;
        if entries.is_empty() || !Self::valid_verdict(verdict, &request.id) {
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
        self.object(&format!("{stem}.verdict.json")).is_some_and(|v| Self::valid_verdict(&v, &request.id))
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

    /// Whether the review is answered: it has a whole answer file, it is a page
    /// to read, or its part answers and moves cover its two or more documents.
    fn is_answered(&mut self, stem: &str, request: &Request) -> bool {
        let count = request.files.len();
        if request.read_only || self.listing.has(&format!("{stem}.verdict.json")) {
            return true;
        }
        if count <= 1 {
            return false;
        }
        let moved = self.moved(stem, request);
        let answered: HashSet<usize> = self.partials(stem, request).into_iter().flat_map(|p| p.1).collect();
        (0..count).all(|i| answered.contains(&i) || moved.contains(&i))
    }

    /// `(ends, aged)` of an answered, revisable review. Its window starts at its
    /// newest answer or revision, and for a page to read when its request was
    /// written. `aged` once the window has passed with every answer and send
    /// taken; `ends` is when it passes, None while one is untaken or when the
    /// window has no start.
    fn age(&mut self, stem: &str, request: &Request) -> (Option<f64>, bool) {
        let answers = self.answer_files(stem, request);
        let start = if request.read_only {
            self.listing.get(&format!("{stem}{REQUEST}")).map(Meta::seconds)
        } else {
            answers.iter().filter_map(|name| self.written_at(name)).reduce(f64::max)
        };
        if self.holds_untaken(stem, &answers) {
            return (None, false);
        }
        (start.map(|at| at + REVISE_SECONDS), start.is_some_and(|at| self.now - at >= REVISE_SECONDS))
    }

    fn moved(&self, stem: &str, request: &Request) -> BTreeSet<usize> {
        (0..request.files.len()).filter(|i| self.listing.has(&format!("{stem}.moved.{i}"))).collect()
    }

    // Newer reviews of the same documents.

    fn later_index(&mut self) -> &HashMap<String, Later> {
        if self.later.is_none() {
            let mut index: HashMap<String, Later> = HashMap::new();
            let listing = self.listing;
            // Names are in stamp order, so the last insert is the newest.
            for (name, _) in listing.0.iter().filter(|e| e.0.ends_with(REQUEST)) {
                let Some(request) = self.request(name) else {
                    continue;
                };
                let stamp = stamp_of(name);
                for key in self.keys(&request).iter().flatten() {
                    let later = index.entry(key.clone()).or_default();
                    later.any = stamp.to_string();
                    if !request.read_only {
                        later.asking = Some(stamp.to_string());
                    }
                }
            }
            self.later = Some(index);
        }
        self.later.get_or_insert_default()
    }

    /// Whether a request with a later stamp lists one of the documents at
    /// `positions`. A page to read is later only for a page to read.
    fn listed_later(&mut self, stem: &str, request: &Request, positions: &[usize]) -> bool {
        let keys = self.keys(request);
        let name = format!("{stem}{REQUEST}");
        let stamp = stamp_of(&name);
        let later = self.later_index();
        positions.iter().filter_map(|&i| keys[i].as_ref()).filter_map(|key| later.get(key)).any(|held| {
            let newest = if request.read_only { Some(&held.any) } else { held.asking.as_ref() };
            newest.is_some_and(|newest| newest.as_str() > stamp)
        })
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

    /// Whether later requests list the review's documents and newer reviews
    /// hold every one of them; a later listing of any of its documents replaces
    /// a page to read.
    fn is_replaced(&mut self, stem: &str, request: &Request) -> bool {
        let all: Vec<usize> = (0..request.files.len()).collect();
        self.listed_later(stem, request, &all)
            && (request.read_only || self.taken_over(stem, request).len() == request.files.len())
    }

    // The question itself.

    /// Whether a review that asks for an answer and has no closed marker waits
    /// on the human.
    fn waits_on_human(&mut self, stem: &str, request: &Request) -> bool {
        if request.read_only {
            return false;
        }
        if !self.is_answered(stem, request) {
            return true;
        }
        // Every document is answered.
        if !request.revisable || self.age(stem, request).1 || self.is_replaced(stem, request) {
            return false;
        }
        let taken_over = self.taken_over(stem, request);
        let all = 0..request.files.len();
        let positions: Vec<usize> = all.filter(|i| !taken_over.contains(i)).collect();
        self.has_open_question(stem, request, &positions)
    }

    fn page_questions(&mut self, path: PathBuf) -> Option<Rc<Vec<String>>> {
        let meta = Meta::of(&fs::metadata(&path).ok()?);
        if let Some((held, ids)) = self.cache.pages.get(&path)
            && *held == meta
        {
            return Some(Rc::clone(ids));
        }
        let text = String::from_utf8_lossy(&fs::read(&path).ok()?).replace("\r\n", "\n").replace('\r', "\n");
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

/// `text` with its character references decoded as Python's `html.unescape`
/// does.
fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at + 1..];
        match decode_reference(rest, &mut out) {
            Some(used) => rest = &rest[used..],
            None => out.push('&'),
        }
    }
    out.push_str(rest);
    out
}

/// Writes into `out` what the reference at the start of `text`, the part after
/// its `&`, stands for, and returns how much of `text` it takes; None when
/// `text` starts no reference.
fn decode_reference(text: &str, out: &mut String) -> Option<usize> {
    let semicolon = |used: usize| used + usize::from(text[used..].starts_with(';'));
    if let Some(number) = text.strip_prefix('#') {
        let (radix, digits) = match number.strip_prefix(['x', 'X']) {
            Some(hex) => (16, hex),
            None => (10, number),
        };
        let length = digits.chars().take_while(|c| c.is_digit(radix)).count();
        if length == 0 {
            return None;
        }
        let code = digits[..length]
            .chars()
            .try_fold(0_u32, |code, c| code.checked_mul(radix)?.checked_add(c.to_digit(radix)?));
        push_numbered(code.unwrap_or(u32::MAX), out);
        return Some(semicolon(text.len() - digits.len() + length));
    }
    let length: usize = text
        .chars()
        .take(32)
        .take_while(|c| !matches!(c, '\t' | '\n' | '\u{c}' | ' ' | '<' | '&' | '#' | ';'))
        .map(char::len_utf8)
        .sum();
    if length == 0 {
        return None;
    }
    // The longest name of the table that the reference starts with.
    let written = &text[..semicolon(length)];
    let mut fields = NAMED.split_terminator('\0');
    let mut found: Option<(&str, &str)> = None;
    while let (Some(name), Some(value)) = (fields.next(), fields.next()) {
        if written.starts_with(name) && found.is_none_or(|(held, _)| name.len() > held.len()) {
            found = Some((name, value));
        }
    }
    let (name, value) = found?;
    out.push_str(value);
    Some(name.len())
}

/// Writes what the numeric reference to `code` stands for: the replacement
/// character for zero, a surrogate and a number past Unicode; the windows-1252
/// character for `0x80` to `0x9F`; nothing for a noncharacter or one of the
/// other control characters HTML rules out; else the character itself.
fn push_numbered(code: u32, out: &mut String) {
    let c = match code {
        0 => Some('\u{fffd}'),
        0xD => Some('\r'),
        0x80..=0x9F => Some(WINDOWS_1252[(code - 0x80) as usize]),
        0x1..=0x8 | 0xB | 0xE..=0x1F | 0x7F | 0xFDD0..=0xFDEF => None,
        _ if code <= 0x10_FFFF && code & 0xFFFE == 0xFFFE => None,
        _ => Some(char::from_u32(code).unwrap_or('\u{fffd}')),
    };
    out.extend(c);
}

/// Seconds since the epoch of a time that Python's `datetime.fromisoformat`
/// reads with a zone, else None.
fn parse_iso(text: &str) -> Option<f64> {
    let bytes = text.as_bytes();
    let split = find_separator(bytes)?;
    let days = parse_date(bytes, split)?;
    // The separator is any one character.
    let start = split
        + match *bytes.get(split)? {
            0..0x80 => 1,
            0xE0..0xF0 => 3,
            0xF0.. => 4,
            _ => 2,
        };
    let zone = start + bytes.get(start..)?.iter().position(|b| matches!(b, b'Z' | b'+' | b'-'))?;
    let ([hour, minute, second], micro, _) = parse_clock(bytes, start, zone)?;
    if hour >= 24 || minute >= 60 || second >= 60 {
        return None;
    }
    let offset = if bytes[zone] == b'Z' {
        if byte_at(bytes, zone + 1) != 0 {
            return None;
        }
        0.0
    } else {
        let ([hours, minutes, seconds], fraction, left) = parse_clock(bytes, zone + 1, bytes.len())?;
        if left {
            return None;
        }
        let whole = hours * 3600 + minutes * 60 + seconds;
        // An offset of zero whole seconds is UTC, whatever its fraction.
        let offset = if whole == 0 { 0.0 } else { f64::from(whole) + f64::from(fraction) / 1e6 };
        if offset >= 86_400.0 {
            return None;
        }
        if bytes[zone] == b'-' { -offset } else { offset }
    };
    let time = f64::from(hour * 3600 + minute * 60 + second) + f64::from(micro) / 1e6;
    Some((days * 86_400) as f64 + time - offset)
}

/// The byte at `at`, 0 past the end.
fn byte_at(text: &[u8], at: usize) -> u8 {
    text.get(at).copied().unwrap_or(0)
}

/// The number that the `count` digits at `at` write.
fn parse_digits(text: &[u8], at: usize, count: usize) -> Option<u32> {
    (at..at + count).try_fold(0, |number, i| {
        let byte = byte_at(text, i);
        byte.is_ascii_digit().then(|| number * 10 + u32::from(byte - b'0'))
    })
}

/// Where the date of an ISO time ends, by the forms a date has: `YYYY-MM-DD`,
/// `YYYYMMDD`, `YYYY-Www[-D]` and `YYYYWww[D]`.
fn find_separator(text: &[u8]) -> Option<usize> {
    let digit = |at: usize| byte_at(text, at).is_ascii_digit();
    let length = text.len();
    let end = match (byte_at(text, 4), byte_at(text, 5)) {
        _ if length == 7 => 7,
        (b'-', b'W') if length < 8 => return None,
        (b'-', b'W') if length > 8 && byte_at(text, 8) == b'-' => match length {
            9 => return None,
            // `YYYY-Www-##` is a week, a separator and the hour.
            _ if length > 10 && digit(10) => 8,
            _ => 10,
        },
        (b'-', b'W') => 8,
        (b'-', _) => 10,
        (b'W', _) => {
            let end = (7..length).find(|&at| !digit(at)).unwrap_or(length.max(7));
            match end {
                ..9 => end,
                _ if end % 2 == 0 => 7,
                _ => 8,
            }
        }
        _ => 8,
    };
    Some(end)
}

/// Days from 1970-01-01 of the date that ends at `split`.
fn parse_date(text: &[u8], split: usize) -> Option<i64> {
    let year = i64::from(parse_digits(text, 0, 4)?);
    let dashed = byte_at(text, 4) == b'-';
    let dash = usize::from(dashed);
    let mut at = 4 + dash;
    if year < 1 {
        return None;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    if byte_at(text, at) == b'W' {
        let week = i64::from(parse_digits(text, at + 1, 2)?);
        at += 3;
        let day = if at < split {
            if dashed && byte_at(text, at) != b'-' {
                return None;
            }
            i64::from(parse_digits(text, at + dash, 1)?)
        } else {
            1
        };
        let first = count_days(year, 1, 1);
        // 0 is Monday; 1970-01-01 is a Thursday.
        let weekday = (first + 3).rem_euclid(7);
        let long = week == 53 && (weekday == 3 || (weekday == 2 && leap));
        if !((1..=52).contains(&week) || long) || !(1..=7).contains(&day) {
            return None;
        }
        let monday = first - weekday + if weekday > 3 { 7 } else { 0 };
        let days = monday + (week - 1) * 7 + day - 1;
        return (days <= count_days(9999, 12, 31)).then_some(days);
    }
    let month = i64::from(parse_digits(text, at, 2)?);
    at += 2;
    if dashed && byte_at(text, at) != b'-' {
        return None;
    }
    let day = i64::from(parse_digits(text, at + dash, 2)?);
    let length = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + i64::from(leap),
        _ => return None,
    };
    (1..=length).contains(&day).then(|| count_days(year, month, day))
}

/// Days from 1970-01-01 in the proleptic Gregorian calendar.
fn count_days(year: i64, month: i64, day: i64) -> i64 {
    let shifted = if month <= 2 { year - 1 } else { year };
    let era = shifted.div_euclid(400);
    let of_era = shifted - era * 400;
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468
}

/// `HH[[:]MM[[:]SS]][.f]` from `at` up to `end`, as CPython's
/// `parse_hh_mm_ss_ff` reads it: hour, minute and second, the microseconds, and
/// whether the text goes on after what was read. One character of any kind may
/// follow a whole field at `end`.
fn parse_clock(text: &[u8], mut at: usize, end: usize) -> Option<([u32; 3], u32, bool)> {
    let mut fields = [0; 3];
    let mut colons = false;
    for i in 0..3 {
        fields[i] = parse_digits(text, at, 2)?;
        at += 2;
        let next = byte_at(text, at);
        at += 1;
        if i == 0 {
            colons = next == b':';
        }
        if at >= end {
            return Some((fields, 0, next != 0));
        }
        if colons && next == b':' {
            continue;
        }
        if next == b'.' || next == b',' {
            break;
        }
        if colons {
            return None;
        }
        at -= 1;
    }
    let length = (end - at).min(6);
    let micro = parse_digits(text, at, length)? * 10_u32.pow(6 - length as u32);
    at += length;
    while byte_at(text, at).is_ascii_digit() {
        at += 1;
    }
    Some((fields, micro, byte_at(text, at) != 0))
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
