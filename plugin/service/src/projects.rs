//! What the main page lists: the projects of `projects.json`, which Compass's
//! `reviewprojects.py` writes, each with its waiting reviews, its reviews and
//! finished tasks of the last 4 weeks, and how many answered reviews are open.
//!
//! The reviews of a project are those of its `.compass` folder and of its linked
//! worktrees'. A project that was read before is looked at by the times of its
//! folders and of the files that hold its rows, and only a vault where one of
//! these changed, or whose rows changed with time alone, is read again.

use std::collections::HashSet;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use sha2::{Digest, Sha256};

use crate::pypath::{self, collapse};
use crate::pytext::parse_iso;
use crate::pyvalue::{self, Value, to_os, write_string};
use crate::records::{self, Info};
use crate::waiting::{Meta, Project, Row, Rows};
use crate::{fault, order, project, proof};

const LIST: &str = "projects.json";
/// How many days back reviews that are over and finished tasks are listed.
const WINDOW_DAYS: i64 = 28;
const DAY: f64 = 24.0 * 3600.0;
/// The most reviews that are over, and the most tasks, listed of one project.
const MOST: usize = 10;
/// A time younger than this may stay the same at the next change: a file
/// system counts time in steps, of up to 2 s.
const STEP: f64 = 2.0;

const PRESENT: &str = "present";
const GONE: &str = "gone";
/// The state of a project whose folder does not answer.
const UNREACHABLE: &str = "not reachable now";

fn now_seconds() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64())
}

/// A file or folder as it was when it was read.
struct Seen {
    path: PathBuf,
    meta: Option<Meta>,
    /// Whether every later change shows in the time or the size.
    settled: bool,
}

impl Seen {
    fn new(path: PathBuf, meta: Option<Meta>) -> Self {
        let settled = meta.is_none_or(|meta| (now_seconds() - meta.seconds()).abs() > STEP);
        Self { path, meta, settled }
    }

    fn look(path: PathBuf) -> Self {
        let meta = Meta::look(&path);
        Self::new(path, meta)
    }

    fn is_same(&self) -> bool {
        self.settled && Meta::look(&self.path) == self.meta
    }
}

/// A listed project.
#[derive(PartialEq)]
pub struct Entry {
    /// What names the project in an address.
    pub key: String,
    /// The project folder as the list writes it.
    path: String,
    name: String,
    pub folder: PathBuf,
}

/// The projects of `projects.json` that are not hidden, by name.
pub struct List {
    seen: Seen,
    pub entries: Vec<Arc<Entry>>,
}

impl List {
    pub fn new(home: &Path) -> Self {
        let path = home.join(LIST);
        Self { seen: Seen { path, meta: None, settled: false }, entries: Vec::new() }
    }

    /// Reads the file again when it changed; whether the list is another one
    /// now. A file that another process holds leaves it as it is.
    pub fn refresh(&mut self) -> bool {
        if self.seen.is_same() {
            return false;
        }
        let seen = Seen::look(self.seen.path.clone());
        let text = match records::read_text(&seen.path) {
            Ok(text) => text.unwrap_or_default(),
            Err(error) if error.kind() == io::ErrorKind::InvalidData => String::new(),
            Err(_) => return false,
        };
        self.seen = seen;
        let entries = read_entries(&text);
        let changed = entries != self.entries;
        self.entries = entries;
        changed
    }

    pub fn find(&self, key: &str) -> Option<&Arc<Entry>> {
        self.entries.iter().find(|entry| entry.key == key)
    }
}

fn read_entries(text: &str) -> Vec<Arc<Entry>> {
    let body = pyvalue::loads(text);
    let Some(Value::Dict(projects)) = body.as_ref().and_then(|body| body.get("projects")) else {
        return Vec::new();
    };
    let mut entries: Vec<(String, Arc<Entry>)> = projects
        .iter()
        .filter(|(_, entry)| !matches!(entry.get("hidden"), Some(Value::Bool(true))))
        .filter_map(|(key, entry)| {
            let path = entry.get("path")?.as_str()?.to_string();
            let folder = PathBuf::from(to_os(&path));
            let name = match pypath::name(&path) {
                "" => path.clone(),
                name => name.to_string(),
            };
            let key = proof::hex(&Sha256::digest(key.as_bytes())[..8]);
            folder.is_absolute().then(|| (name.to_lowercase(), Arc::new(Entry { key, path, name, folder })))
        })
        .collect();
    order::sort_by(&mut entries, |(a, first), (b, second)| (a, &first.path).cmp(&(b, &second.path)));
    entries.into_iter().map(|(_, entry)| entry).collect()
}

/// The linked worktrees of the checkout that holds a project folder.
#[derive(Default)]
struct Trees {
    /// The nearest folder at or above the project folder that holds a `.git`.
    root: Option<PathBuf>,
    /// The folder of git's records of them, and in each record the file that
    /// names its worktree.
    seen: Vec<Seen>,
    /// The `.compass` folder that each would have for the project.
    vaults: Vec<PathBuf>,
}

impl Trees {
    fn find_root(folder: &Path) -> Option<PathBuf> {
        let holds_git = |path: &&Path| {
            fault::tick();
            path.join(".git").exists()
        };
        folder.ancestors().find(holds_git).map(Path::to_path_buf)
    }

    /// The worktrees by the records in `<root>/.git/worktrees`, as
    /// `_worktrees_of` of `reviewprojects.py` reads them.
    fn read(folder: &Path, root: Option<PathBuf>) -> Self {
        let Some(root) = root else {
            return Self::default();
        };
        let mut trees = Self { seen: vec![Seen::look(root.join(".git").join("worktrees"))], ..Self::default() };
        fault::tick();
        let records = fs::read_dir(&trees.seen[0].path).into_iter().flatten().filter_map(Result::ok);
        let mut records: Vec<PathBuf> = records.map(|record| record.path()).collect();
        order::sort(&mut records);
        let inside = folder.strip_prefix(&root).unwrap_or(Path::new(""));
        for record in records {
            let named = Seen::look(record.join("gitdir"));
            fault::tick();
            let pointer = fs::read_to_string(&named.path);
            trees.seen.push(named);
            // The path of the worktree's `.git`, absolute or relative to the record.
            if let Ok(pointer) = pointer
                && let Some(tree) = collapse(&record.join(pointer.trim()), true).parent()
            {
                trees.vaults.push(tree.join(inside).join(".compass"));
            }
        }
        trees.root = Some(root);
        trees
    }
}

/// The reviews of one vault as they were read.
struct Vault {
    folder: PathBuf,
    /// The folder with its links followed, None when it is not there.
    place: Option<PathBuf>,
    /// The review folder and the files that hold the rows.
    seen: Vec<Seen>,
    rows: Rows,
    /// What has been parsed of the vault, while it is kept.
    project: Option<Project>,
}

impl Vault {
    fn new(folder: PathBuf) -> Self {
        Self { folder, place: None, seen: Vec::new(), rows: Rows::default(), project: None }
    }

    fn is_current(&self) -> bool {
        !self.seen.is_empty()
            && now_seconds() < self.rows.until
            && project::resolve(&self.folder) == self.place
            && self.seen.iter().all(Seen::is_same)
    }

    fn read(&mut self) {
        let place = project::resolve(&self.folder);
        if place != self.place {
            self.project = None;
            self.place = place;
            self.rows = Rows::default();
        }
        let project = self.project.get_or_insert_with(|| Project::open(&self.folder));
        // Looked at first, so that a change during the reading shows.
        let review = Seen::look(project.review_folder().to_path_buf());
        let Ok(rows) = project.read_rows(WINDOW_DAYS as f64 * DAY, MOST) else {
            // The rows stay as they are, and the next look reads them again.
            self.seen.clear();
            return;
        };
        self.rows = rows;
        let files = std::mem::take(&mut self.rows.files);
        self.seen = files.into_iter().map(|(path, meta)| Seen::new(path, meta)).collect();
        self.seen.insert(0, review);
    }
}

/// The finished tasks of `archive/done.md` as they were read on `day`.
struct Tasks {
    seen: Seen,
    day: i64,
    /// `(date, text)` of each.
    rows: Vec<(String, String)>,
}

/// A project as it was read.
pub struct Kept {
    folder: PathBuf,
    trees: Trees,
    /// The project's own vault, then those of its worktrees.
    vaults: Vec<Vault>,
    tasks: Tasks,
}

impl Kept {
    fn new(folder: &Path) -> Self {
        let done = folder.join(".compass").join("archive").join("done.md");
        Self {
            folder: folder.to_path_buf(),
            trees: Trees::default(),
            vaults: vec![Vault::new(folder.join(".compass"))],
            tasks: Tasks { seen: Seen { path: done, meta: None, settled: false }, day: 0, rows: Vec::new() },
        }
    }

    /// Lets go of what only makes the next reading quicker.
    pub fn forget_parsed(&mut self) {
        for vault in &mut self.vaults {
            vault.project = None;
        }
    }

    /// Reads again what changed; whether anything did.
    fn refresh(&mut self) -> bool {
        let mut changed = false;
        let root = Trees::find_root(&self.folder);
        if root != self.trees.root || !self.trees.seen.iter().all(Seen::is_same) {
            changed = true;
            self.trees = Trees::read(&self.folder, root);
            let mut held: Vec<Vault> = self.vaults.drain(1..).collect();
            for folder in &self.trees.vaults {
                let at = held.iter().position(|vault| vault.folder == *folder);
                self.vaults.push(at.map_or_else(|| Vault::new(folder.clone()), |at| held.swap_remove(at)));
            }
        }
        for vault in &mut self.vaults {
            if !vault.is_current() {
                changed = true;
                vault.read();
            }
        }
        let today = count_today();
        if today != self.tasks.day || !self.tasks.seen.is_same() {
            changed = true;
            let seen = Seen::look(self.tasks.seen.path.clone());
            fault::tick();
            let text = fs::read(&seen.path).unwrap_or_default();
            let rows = read_tasks(&pyvalue::hold(String::from_utf8_lossy(&text).into_owned()), today);
            self.tasks = Tasks { seen, day: today, rows };
        }
        changed
    }
}

/// What a look at a project found.
pub struct Look {
    /// The project, None when its folder is not there.
    pub kept: Option<Kept>,
    /// The project as JSON, empty when it is not listed; None when it is as the
    /// look before found it.
    pub text: Option<String>,
}

/// Looks at the project of `entry`, which `kept` holds as it was read before.
/// With `parsed`, what was parsed of it is kept for the next look.
pub fn look(entry: &Entry, kept: Option<Kept>, parsed: bool) -> Look {
    let state = read_state(&entry.folder);
    let in_worktrees = is_in_worktrees(&entry.folder);
    if state != PRESENT {
        // The folder of a worktree that was removed is no project.
        let holds_worktrees = || entry.folder.ancestors().nth(3).is_some_and(Path::is_dir);
        let leftover = state == GONE && in_worktrees && holds_worktrees();
        let text = if leftover { String::new() } else { format_project(entry, state, None) };
        return Look { kept: None, text: Some(text) };
    }
    let held = kept.filter(|kept| kept.folder == entry.folder);
    let is_new = held.is_none();
    let mut kept = held.unwrap_or_else(|| Kept::new(&entry.folder));
    let changed = kept.refresh() || is_new;
    if !parsed {
        kept.forget_parsed();
    }
    let text = changed.then(|| {
        // What is left of a removed worktree is listed while a review in it waits.
        let is_checkout = kept.trees.root.as_deref() == Some(entry.folder.as_path());
        if in_worktrees && !is_checkout && kept.vaults[0].rows.waiting.is_empty() {
            return String::new();
        }
        format_project(entry, state, Some(&kept))
    });
    Look { kept: Some(kept), text }
}

/// Whether the project folder is there, by the rules of `_look` in
/// `reviewprojects.py`.
fn read_state(folder: &Path) -> &'static str {
    fault::tick();
    match fs::metadata(folder) {
        Ok(_) => PRESENT,
        Err(error) if error.kind() == io::ErrorKind::NotFound && folder.parent().is_some_and(Path::is_dir) => GONE,
        Err(_) => UNREACHABLE,
    }
}

/// Whether `folder` is directly in a `.claude/worktrees`.
fn is_in_worktrees(folder: &Path) -> bool {
    let mut above = folder.ancestors().skip(1).map(|path| path.file_name());
    let mut is_named = |name: &str| above.next().flatten().is_some_and(|held| held.eq_ignore_ascii_case(name));
    is_named("worktrees") && is_named(".claude")
}

/// The project of `entry` with no reviews and the state `UNREACHABLE`.
pub fn format_unreachable(entry: &Entry) -> String {
    format_project(entry, UNREACHABLE, None)
}

/// The project as one JSON object, with the rows of `kept`.
fn format_project(entry: &Entry, state: &str, kept: Option<&Kept>) -> String {
    let mut out = String::from("{");
    for (name, value) in [("key", entry.key.as_str()), ("path", &entry.path), ("name", &entry.name), ("state", state)] {
        out.push_str(&format!("\"{name}\":"));
        write_string(&mut out, value);
        out.push(',');
    }
    // Two folders that are one by a link count once.
    let mut places = HashSet::new();
    let vaults = kept.map_or(&[][..], |kept| &kept.vaults).iter();
    let vaults: Vec<&Vault> =
        vaults.filter(|vault| vault.place.as_ref().is_some_and(|place| places.insert(place))).collect();
    let mut waiting: Vec<&Row> = vaults.iter().flat_map(|vault| &vault.rows.waiting).collect();
    // Two of one time stay in the order their vault gives them.
    order::sort_by(&mut waiting, |a, b| b.at.total_cmp(&a.at));
    write_rows(&mut out, "waiting", "sent", &waiting);
    let mut ended: Vec<&Row> = vaults.iter().flat_map(|vault| &vault.rows.ended).collect();
    order::sort_by(&mut ended, |a, b| b.at.total_cmp(&a.at));
    ended.truncate(MOST);
    write_rows(&mut out, "ended", "answered_at", &ended);
    out.push_str("\"tasks\":[");
    for (at, (date, text)) in kept.iter().flat_map(|kept| &kept.tasks.rows).enumerate() {
        out.push_str(if at > 0 { ",{\"date\":" } else { "{\"date\":" });
        write_string(&mut out, date);
        out.push_str(",\"text\":");
        write_string(&mut out, text);
        out.push('}');
    }
    let answered: usize = vaults.iter().map(|vault| vault.rows.answered).sum();
    out.push_str(&format!("],\"answered\":{answered}}}"));
    out
}

/// Appends the member `name`, a list of `rows` whose time is called `time`.
fn write_rows(out: &mut String, name: &str, time: &str, rows: &[&Row]) {
    out.push_str(&format!("\"{name}\":["));
    for (at, row) in rows.iter().enumerate() {
        out.push_str(if at > 0 { ",{\"id\":" } else { "{\"id\":" });
        write_string(out, &row.id);
        out.push_str(",\"question\":");
        write_string(out, &row.title);
        out.push_str(&format!(",\"{time}\":{}}}", row.at));
    }
    out.push_str("],");
}

/// The day of `date`, `YYYY-MM-DD`, in days since the epoch.
fn count_days(date: &str) -> Option<i64> {
    let bytes = date.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return None;
    }
    parse_iso(&format!("{date}T00:00Z")).map(|at| (at / DAY) as i64)
}

/// Today's day, in this machine's time zone.
fn count_today() -> i64 {
    let [year, month, day, ..] = fault::local_time();
    count_days(&format!("{year:04}-{month:02}-{day:02}")).unwrap_or(0)
}

/// `(date, text)` of the checked top-level tasks of a done log that stand under
/// the `## YYYY-MM-DD` heading of a day at most `WINDOW_DAYS` before `today`,
/// the `MOST` newest: the newest day first, and the later line of a day first.
/// Lines in fenced code are no tasks.
fn read_tasks(text: &str, today: i64) -> Vec<(String, String)> {
    let mut found: Vec<(i64, usize, &str, &str)> = Vec::new();
    let mut fence = None;
    let mut section = None;
    for (at, line) in text.split('\n').enumerate() {
        let line = line.trim_end();
        let start = line.trim_start();
        let mark = start.chars().next().filter(|mark| ['`', '~'].contains(mark));
        let after = mark.map_or(start, |mark| start.trim_start_matches(mark));
        let marks = start.len() - after.len();
        if let Some((opened, least)) = fence {
            if mark == Some(opened) && marks >= least && after.is_empty() {
                fence = None;
            }
            continue;
        }
        // Text between backticks on one line opens no fence.
        if let Some(mark) = mark.filter(|&mark| marks >= 3 && !(mark == '`' && after.contains('`'))) {
            fence = Some((mark, marks));
            continue;
        }
        if line.starts_with("# ") || line.starts_with("## ") {
            section = line.strip_prefix("## ").and_then(|date| Some((count_days(date)?, date)));
            continue;
        }
        let task = ["- [x] ", "- [X] "].into_iter().find_map(|checked| line.strip_prefix(checked));
        if let (Some(task), Some((day, date))) = (task, section)
            && today - day <= WINDOW_DAYS
        {
            found.push((day, at, date, task));
        }
    }
    order::sort_by(&mut found, |a, b| (b.0, b.1).cmp(&(a.0, a.1)));
    found.into_iter().take(MOST).map(|(_, _, date, task)| (date.to_string(), task.to_string())).collect()
}

/// A review that is to be opened.
pub struct Review {
    /// The `.compass` folder that holds it, resolved as an attach resolves it.
    pub vault: PathBuf,
    /// The surface its request names, empty when it names none.
    pub surface: String,
    pub request: PathBuf,
    /// The `serve.json` of the vault, empty when it cannot be read.
    pub info: Info,
}

/// The file at `path` in the form that `project::resolve` gives its folder.
fn resolve_file(path: &Path) -> PathBuf {
    let folder = path.parent().and_then(project::resolve);
    folder.zip(path.file_name()).map_or_else(|| path.to_path_buf(), |(folder, name)| folder.join(name))
}

/// The review `id` of the project at `folder` or of one of its linked
/// worktrees; None when neither holds it.
pub fn find_review(folder: &Path, id: &str) -> Option<Review> {
    let trees = Trees::read(folder, Trees::find_root(folder));
    let vaults = std::iter::once(folder.join(".compass")).chain(trees.vaults);
    vaults.filter_map(|vault| project::resolve(&vault)).find_map(|vault| {
        let (request, surface) = Project::open(&vault).find_request(id)?;
        let request = resolve_file(&request);
        let info = records::read_info(&vault).unwrap_or_default();
        Some(Review { vault, surface, request, info })
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_task_counts_under_its_day_alone() {
        let today = count_days("2026-12-24").unwrap();
        let text = "## 2026-11-26\n- [x] edge\n## 2026-11-25\n- [x] too old\n## 2026-13-01\n- [x] no such day\n\
                    ## 2026-12-24\r\n- [x] today\r\n~~~~\n- [x] fenced\n```\n~~~\n- [x] too\n~~~~\n## Notes\n- [x] no day\n";
        let found = read_tasks(text, today);
        let rows: Vec<(&str, &str)> = found.iter().map(|(date, text)| (date.as_str(), text.as_str())).collect();
        assert_eq!(rows, [("2026-12-24", "today"), ("2026-11-26", "edge")]);
    }
}
