//! What the main page lists: the projects of `projects.json`, which Compass's
//! `reviewprojects.py` writes, each with its waiting reviews, its reviews and
//! finished tasks of the last 4 weeks, and how many answered reviews are open.
//!
//! The reviews of a project are those of its `.compass` folder and of its linked
//! worktrees'. A project that was read before is looked at by the times of its
//! folders and of the files that hold its rows, and only a vault where one of
//! these changed, or whose rows changed with time alone, is read again. The time
//! of each file is asked of the file, since its entry in a folder listing can be
//! older. Where the checkout and the vaults are is looked up again every `PLACES`,
//! and at a `thorough` look. So is the time of an answer file older than `RECENT`:
//! Compass makes or replaces such a file, which gives the review folder a new time
//! at once, and only another program's write into an old one waits for `PLACES`.
//!
//! What cannot be read while another process holds it stays as it was read
//! before, and the next look reads it again.
//!
//! A vault that two projects lead to counts for one of them: `choose_owners`.

use std::collections::{HashMap, HashSet};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use sha2::{Digest, Sha256};

use crate::pypath::{self, collapse, normcase};
use crate::pytext::parse_iso;
use crate::pyvalue::{self, Value, to_os, write_string};
use crate::records::{self, Info};
use crate::waiting::{Meta, Project, Row, Rows, is_absence};
use crate::{fault, project, proof};

const LIST: &str = "projects.json";
/// How many days back reviews that are over and finished tasks are listed.
const WINDOW_DAYS: i64 = 28;
const DAY: f64 = 24.0 * 3600.0;
/// The most reviews that are over, and the most tasks, listed of one project.
const MOST: usize = 10;
/// How long the places of a project's checkout and vaults are taken as they were
/// found.
const PLACES: Duration = Duration::from_secs(30);
/// The age in seconds up to which each look asks for the time of an answer file.
const RECENT: f64 = 60.0;
/// How long the list is tried again while another process holds it, and the pause
/// between two tries.
const LIST_WAIT: Duration = Duration::from_millis(500);
const LIST_PAUSE: Duration = Duration::from_millis(25);

const PRESENT: &str = "present";
const GONE: &str = "gone";
/// The state of a project whose folder does not answer.
const UNREACHABLE: &str = "not reachable now";

fn now_seconds() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |since| since.as_secs_f64())
}

/// The folder at `path` as `project::resolve` names it, None when there is none.
/// The error is of a folder that cannot be looked up now.
fn find_place(path: &Path) -> io::Result<Option<PathBuf>> {
    match project::resolve(path) {
        // What stands there and is no folder holds no vault.
        None if Meta::find(path)?.is_some() && !path.is_file() => Err(io::ErrorKind::PermissionDenied.into()),
        place => Ok(place),
    }
}

/// A file or folder as it was when it was read.
#[derive(Clone)]
struct Seen {
    path: PathBuf,
    meta: Option<Meta>,
    /// Whether every later change shows in the time or the size.
    settled: bool,
}

impl Seen {
    fn new(path: PathBuf, meta: Option<Meta>) -> Self {
        let settled = meta.is_none_or(Meta::is_settled);
        Self { path, meta, settled }
    }

    fn look(path: PathBuf) -> Self {
        let meta = Meta::look(&path);
        Self::new(path, meta)
    }

    /// One that has yet to be read.
    fn unread(path: PathBuf) -> Self {
        Self { path, meta: None, settled: false }
    }

    fn is_same(&self) -> bool {
        self.settled && Meta::find(&self.path).is_ok_and(|meta| meta == self.meta)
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
#[derive(Clone)]
pub struct List {
    seen: Seen,
    pub entries: Vec<Arc<Entry>>,
    /// Whether the file was read once, or was not there.
    pub is_read: bool,
}

impl List {
    pub fn new(home: &Path) -> Self {
        Self { seen: Seen::unread(home.join(LIST)), entries: Vec::new(), is_read: false }
    }

    /// Whether the file is as it was read, which one look at its time tells.
    pub fn is_current(&self) -> bool {
        self.seen.is_same()
    }

    /// Reads the file. One that another process holds for longer than `LIST_WAIT`
    /// leaves the list as it is, to be read again.
    pub fn read(mut self) -> Self {
        let began = Instant::now();
        loop {
            let seen = Seen::look(self.seen.path.clone());
            let text = match fs::read(&seen.path) {
                Ok(bytes) => String::from_utf8(bytes).unwrap_or_default(),
                Err(error) if is_absence(&error) => String::new(),
                Err(_) if began.elapsed() < LIST_WAIT => {
                    thread::sleep(LIST_PAUSE);
                    continue;
                }
                Err(_) => {
                    self.seen.settled = false;
                    return self;
                }
            };
            let entries = read_entries(text.strip_prefix('\u{feff}').unwrap_or(&text));
            return Self { seen, entries, is_read: true };
        }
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
    let mut entries: Vec<Arc<Entry>> = projects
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
            folder.is_absolute().then(|| Arc::new(Entry { key, path, name, folder }))
        })
        .collect();
    entries.sort_by_cached_key(|entry| (entry.name.to_lowercase(), entry.path.clone()));
    entries
}

/// The linked worktrees of the checkout that holds a project folder.
#[derive(Default)]
struct Trees {
    /// The nearest folder at or above the project folder that holds a `.git`.
    root: Option<PathBuf>,
    /// The folder of git's records of them, and in each record the file that
    /// names its worktree.
    seen: Vec<Seen>,
    /// The file of each record, and the `.compass` folder that its worktree would
    /// have for the project.
    vaults: Vec<(PathBuf, PathBuf)>,
    /// Whether another process kept a record from being read.
    is_held: bool,
}

impl Trees {
    /// The nearest folder at or above `folder` that holds a `.git`.
    fn find_root(folder: &Path) -> io::Result<Option<PathBuf>> {
        for path in folder.ancestors() {
            if Meta::find(&path.join(".git"))?.is_some() {
                return Ok(Some(path.to_path_buf()));
            }
        }
        Ok(None)
    }

    /// The worktrees by the records in `<root>/.git/worktrees`, as
    /// `_worktrees_of` of `reviewprojects.py` reads them. What cannot be read now
    /// is as `last` holds it.
    fn read(folder: &Path, root: Option<PathBuf>, last: Self) -> Self {
        let Some(root) = root else {
            return Self::default();
        };
        let last = if last.root.as_ref() == Some(&root) { last } else { Self::default() };
        let mut trees = Self { seen: vec![Seen::look(root.join(".git").join("worktrees"))], ..Self::default() };
        fault::tick();
        let found = fs::read_dir(&trees.seen[0].path).and_then(|found| found.collect::<io::Result<Vec<_>>>());
        let mut records: Vec<PathBuf> = match found {
            Ok(found) => found.into_iter().map(|record| record.path()).collect(),
            Err(error) if is_absence(&error) => Vec::new(),
            Err(_) => {
                trees.seen[0].settled = false;
                return Self { root: Some(root), vaults: last.vaults, is_held: true, ..trees };
            }
        };
        records.sort();
        let inside = folder.strip_prefix(&root).unwrap_or(Path::new(""));
        for record in records {
            let mut named = Seen::look(record.join("gitdir"));
            fault::tick();
            let vault = match fs::read(&named.path) {
                // The path of the worktree's `.git`, absolute or relative to the record.
                Ok(pointer) => String::from_utf8(pointer).ok().and_then(|pointer| {
                    let tree = collapse(&record.join(pointer.trim()), true);
                    Some(tree.parent()?.join(inside).join(".compass"))
                }),
                Err(error) if is_absence(&error) => None,
                Err(_) => {
                    named.settled = false;
                    trees.is_held = true;
                    last.vaults.iter().find(|(path, _)| *path == named.path).map(|(_, vault)| vault.clone())
                }
            };
            trees.vaults.extend(vault.map(|vault| (named.path.clone(), vault)));
            trees.seen.push(named);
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
    /// The review folder and the pages with the questions of the rows, none when
    /// the rows are to be read again.
    seen: Vec<Seen>,
    /// The files in the review folder that hold the rows.
    answers: Vec<Seen>,
    rows: Arc<Rows>,
    /// What has been parsed of the vault, while it is kept.
    project: Option<Project>,
}

impl Vault {
    fn new(folder: PathBuf) -> Self {
        Self { folder, place: None, seen: Vec::new(), answers: Vec::new(), rows: Arc::default(), project: None }
    }

    /// Whether nothing changed since the vault was read. Its place is looked up
    /// where `places` says so, or it had none, and an old answer file is looked at
    /// where `places` says so.
    fn is_current(&self, places: bool) -> bool {
        let since = now_seconds() - RECENT;
        let is_old = |answer: &Seen| answer.settled && answer.meta.is_some_and(|meta| meta.seconds() < since);
        !self.seen.is_empty()
            && now_seconds() < self.rows.until
            && (!places && self.place.is_some() || find_place(&self.folder).is_ok_and(|place| place == self.place))
            && self.seen.iter().all(Seen::is_same)
            && self.answers.iter().all(|answer| !places && is_old(answer) || answer.is_same())
    }

    fn read(&mut self) {
        let Ok(place) = find_place(&self.folder) else {
            self.seen.clear();
            return;
        };
        if place != self.place {
            self.project = None;
            self.rows = Arc::default();
            self.place = place;
        }
        let project = self.project.get_or_insert_with(|| Project::open(&self.folder));
        // Looked at first, so that a change during the reading shows.
        let review = Seen::look(project.review_folder().to_path_buf());
        let Ok(mut rows) = project.read_rows(WINDOW_DAYS as f64 * DAY, MOST) else {
            self.seen.clear();
            return;
        };
        let files = rows.files.drain(..).map(|(path, meta)| Seen::new(path, meta));
        (self.answers, self.seen) = files.partition(|file| file.path.parent() == Some(project.review_folder()));
        self.seen.push(review);
        if !rows.is_whole {
            rows.keep_unknown(&self.rows);
            self.seen.clear();
        }
        self.rows = Arc::new(rows);
    }
}

/// The finished tasks of `archive/done.md` as they were read on `day`.
struct Tasks {
    seen: Seen,
    day: i64,
    /// `(date, text)` of each.
    rows: Arc<Vec<(String, String)>>,
}

/// A project as it was read.
pub struct Kept {
    folder: PathBuf,
    trees: Trees,
    /// The project's own vault, then those of its worktrees.
    vaults: Vec<Vault>,
    tasks: Tasks,
    /// When the checkout and the vaults were last looked up, None when they are to
    /// be at the next look.
    placed: Option<Instant>,
}

impl Kept {
    fn new(folder: &Path) -> Self {
        let done = folder.join(".compass").join("archive").join("done.md");
        Self {
            folder: folder.to_path_buf(),
            trees: Trees::default(),
            vaults: vec![Vault::new(folder.join(".compass"))],
            tasks: Tasks { seen: Seen::unread(done), day: 0, rows: Arc::default() },
            placed: None,
        }
    }

    /// Lets go of what only makes the next reading quicker.
    pub fn forget_parsed(&mut self) {
        for vault in &mut self.vaults {
            vault.project = None;
        }
    }

    /// Reads again what changed; whether anything did. With `thorough`, the
    /// checkout and the vaults are looked up as well.
    fn refresh(&mut self, thorough: bool) -> bool {
        let mut changed = false;
        let places = thorough || self.placed.is_none_or(|at| at.elapsed() >= PLACES);
        let mut root = self.trees.root.clone();
        if places {
            let found = Trees::find_root(&self.folder);
            self.placed = found.is_ok().then(Instant::now);
            root = found.unwrap_or(root);
        }
        if root != self.trees.root || !self.trees.seen.iter().all(Seen::is_same) {
            changed = true;
            let last = std::mem::take(&mut self.trees);
            self.trees = Trees::read(&self.folder, root, last);
            let mut held: Vec<Vault> = self.vaults.drain(1..).collect();
            for (_, folder) in &self.trees.vaults {
                let at = held.iter().position(|vault| vault.folder == *folder);
                self.vaults.push(at.map_or_else(|| Vault::new(folder.clone()), |at| held.swap_remove(at)));
            }
        }
        for vault in &mut self.vaults {
            if !vault.is_current(places) {
                changed = true;
                vault.read();
            }
        }
        let today = count_today();
        if today != self.tasks.day || !self.tasks.seen.is_same() {
            changed = true;
            let seen = Seen::look(self.tasks.seen.path.clone());
            fault::tick();
            let text = match fs::read(&seen.path) {
                Err(error) if is_absence(&error) => Ok(Vec::new()),
                read => read,
            };
            if let Ok(text) = text {
                let rows = read_tasks(&pyvalue::hold(String::from_utf8_lossy(&text).into_owned()), today);
                self.tasks = Tasks { seen, day: today, rows: Arc::new(rows) };
            } else {
                self.tasks.seen.settled = false;
            }
        }
        changed
    }
}

/// What a look at a project found.
pub struct Look {
    /// The project, None when its folder is not there.
    pub kept: Option<Kept>,
    /// The project for the list; None when it is as the look before found it.
    pub found: Option<Found>,
}

/// One vault of a project, for the list.
struct Reviews {
    /// The folder with its links followed.
    place: PathBuf,
    /// Whether the way the project leads there goes over a link.
    is_linked: bool,
    /// Whether it is the vault of a linked worktree.
    of_worktree: bool,
    rows: Arc<Rows>,
}

/// A project as a look found it.
pub struct Found {
    state: &'static str,
    /// Whether the list leaves it out.
    is_left_out: bool,
    /// Whether the project's own vault is reached over a link.
    is_linked: bool,
    vaults: Vec<Reviews>,
    tasks: Arc<Vec<(String, String)>>,
}

impl Found {
    fn empty(state: &'static str) -> Self {
        Self { state, is_left_out: false, is_linked: false, vaults: Vec::new(), tasks: Arc::default() }
    }

    /// A project whose folder does not answer.
    pub fn unreachable() -> Self {
        Self::empty(UNREACHABLE)
    }

    fn of(kept: &Kept) -> Self {
        let mut places = HashSet::new();
        let vaults = kept.vaults.iter().enumerate().filter_map(|(at, vault)| {
            let place = vault.place.as_ref().filter(|place| places.insert(*place))?;
            let is_linked = normcase(vault.folder.as_os_str()) != normcase(place.as_os_str());
            Some(Reviews { place: place.clone(), is_linked, of_worktree: at > 0, rows: Arc::clone(&vault.rows) })
        });
        let vaults: Vec<Reviews> = vaults.collect();
        let is_linked = vaults.first().is_some_and(|vault| vault.is_linked && !vault.of_worktree);
        Self { is_linked, vaults, tasks: Arc::clone(&kept.tasks.rows), ..Self::empty(PRESENT) }
    }
}

/// Looks at the project of `entry`, which `kept` holds as it was read before.
/// With `parsed`, what was parsed of it is kept for the next look, and with
/// `thorough`, its checkout and vaults are looked up again.
pub fn look(entry: &Entry, kept: Option<Kept>, parsed: bool, thorough: bool) -> Look {
    let state = read_state(&entry.folder);
    let in_worktrees = is_in_worktrees(&entry.folder);
    if state != PRESENT {
        // The folder of a worktree that was removed is no project.
        let holds_worktrees = || entry.folder.ancestors().nth(3).is_some_and(Path::is_dir);
        let is_left_out = state == GONE && in_worktrees && holds_worktrees();
        return Look { kept: None, found: Some(Found { is_left_out, ..Found::empty(state) }) };
    }
    let held = kept.filter(|kept| kept.folder == entry.folder);
    let is_new = held.is_none();
    let mut kept = held.unwrap_or_else(|| Kept::new(&entry.folder));
    let changed = kept.refresh(thorough) || is_new;
    if !parsed {
        kept.forget_parsed();
    }
    let found = changed.then(|| {
        // What is left of a removed worktree is listed while a review in it waits.
        let is_checkout = kept.trees.root.as_deref() == Some(entry.folder.as_path());
        let is_left_out = in_worktrees && !is_checkout && kept.vaults[0].rows.waiting.is_empty();
        Found { is_left_out, ..Found::of(&kept) }
    });
    Look { kept: Some(kept), found }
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

/// The project each vault counts for, by the vault's place, where two of `found`
/// lead to one: a project with a vault of its own before one that is a link, the
/// project that leads there over no link before one that does, the main checkout
/// before its worktree, and then the first of the list.
fn choose_owners<'a>(found: &[(&Entry, &'a Found)]) -> HashMap<&'a Path, usize> {
    let mut owners: HashMap<&Path, ((bool, bool, bool), usize)> = HashMap::new();
    for (at, (_, found)) in found.iter().enumerate().filter(|(_, (_, found))| !found.is_left_out) {
        for vault in &found.vaults {
            let rank = (found.is_linked, vault.is_linked, !vault.of_worktree);
            let owner = owners.entry(&vault.place).or_insert((rank, at));
            if rank < owner.0 {
                *owner = (rank, at);
            }
        }
    }
    owners.into_iter().map(|(place, (_, at))| (place, at)).collect()
}

/// The list as JSON. A project whose every vault counts for another one is left
/// out of it.
pub fn format_projects(found: &[(&Entry, &Found)]) -> String {
    let owners = choose_owners(found);
    let mut out = String::from("{\"projects\":[");
    for (at, (entry, found)) in found.iter().enumerate().filter(|(_, (_, found))| !found.is_left_out) {
        let vaults: Vec<&Rows> = found
            .vaults
            .iter()
            .filter(|vault| owners.get(vault.place.as_path()) == Some(&at))
            .map(|vault| &*vault.rows)
            .collect();
        if vaults.is_empty() && !found.vaults.is_empty() {
            continue;
        }
        if !out.ends_with('[') {
            out.push(',');
        }
        write_project(&mut out, entry, found, &vaults);
    }
    out.push_str("]}");
    out
}

/// Appends the project as one JSON object, with the rows of `vaults`.
fn write_project(out: &mut String, entry: &Entry, found: &Found, vaults: &[&Rows]) {
    out.push('{');
    let fields = [("key", entry.key.as_str()), ("path", &entry.path), ("name", &entry.name), ("state", found.state)];
    for (name, value) in fields {
        out.push_str(&format!("\"{name}\":"));
        write_string(out, value);
        out.push(',');
    }
    let mut waiting: Vec<&Row> = vaults.iter().flat_map(|rows| &rows.waiting).collect();
    // Two of one time stay in the order their vault gives them.
    waiting.sort_by(|a, b| b.at.total_cmp(&a.at));
    write_rows(out, "waiting", "sent", &waiting);
    let mut ended: Vec<&Row> = vaults.iter().flat_map(|rows| &rows.ended).collect();
    ended.sort_by(|a, b| b.at.total_cmp(&a.at));
    ended.truncate(MOST);
    write_rows(out, "ended", "answered_at", &ended);
    out.push_str("\"tasks\":[");
    for (at, (date, text)) in found.tasks.iter().enumerate() {
        out.push_str(if at > 0 { ",{\"date\":" } else { "{\"date\":" });
        write_string(out, date);
        out.push_str(",\"text\":");
        write_string(out, text);
        out.push('}');
    }
    let answered: usize = vaults.iter().map(|rows| rows.answered).sum();
    out.push_str(&format!("],\"answered\":{answered}}}"));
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
    found.sort_by(|a, b| (b.0, b.1).cmp(&(a.0, a.1)));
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
/// worktrees; None when neither holds it. The error is of a file that is held
/// and may name it.
pub fn find_review(folder: &Path, id: &str) -> io::Result<Option<Review>> {
    let trees = Trees::read(folder, Trees::find_root(folder)?, Trees::default());
    let mut is_held = trees.is_held;
    let vaults = std::iter::once(folder.join(".compass")).chain(trees.vaults.into_iter().map(|(_, vault)| vault));
    for vault in vaults.filter_map(|vault| project::resolve(&vault)) {
        match Project::open(&vault).find_request(id) {
            Ok(Some((request, surface))) => {
                let request = resolve_file(&request);
                let info = records::read_info(&vault).unwrap_or_default();
                return Ok(Some(Review { vault, surface, request, info }));
            }
            Ok(None) => {}
            Err(_) => is_held = true,
        }
    }
    if is_held { Err(io::ErrorKind::PermissionDenied.into()) } else { Ok(None) }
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
