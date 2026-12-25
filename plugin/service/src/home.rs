//! The main port's routes for the page of every project. `<t>` is the page
//! token, which only a holder of the machine secret can make:
//!
//! - `GET /home/<t>/list`: the list of `projects` as JSON, read for the request.
//! - `GET /home/<t>/events`: an event stream, the connection of a main page. Each
//!   event is the whole list: one at once, and one after each change.
//! - `GET /go/<t>/<project key>/<review id>`: opens a review. One of the browser
//!   attaches its project and is answered 303 with the review's address, the one
//!   answer of these routes that holds a review's token. One of an editor opens
//!   there and is answered 204.
//!
//! A wrong token or a foreign Host is answered 403. Every answer keeps other
//! sites from framing it.
//!
//! The list is made in rounds: a round looks at each project once. One starts
//! when a request waits for it, and every `LOOK` while a main page is connected;
//! with neither, no project is looked at. A changed `projects.json` is read by a
//! thread beside the looks, and until it is read the projects are those it named
//! before. The threads of a round end with it. A
//! project that is slow to read has another thread take the rest. After
//! `READ_LIMIT` the pages are sent the list without waiting for it, with its rows
//! as they were known, and after `ASK_LIMIT` a request is answered with it as not
//! reachable. One whose single read is over `READ_LIMIT` is listed as not
//! reachable at once. The rounds pass over a project that is still being read.

use std::collections::{HashMap, HashSet, VecDeque};
use std::env;
use std::ffi::OsString;
use std::fmt::Write as _;
use std::fs::OpenOptions;
use std::io::{self, Write as _};
use std::mem;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use mio::{Token, Waker};

use crate::fault::{self, Context, Progress, READ_LIMIT};
use crate::http::Request;
use crate::project::{STACK, resolve};
use crate::projects::{self, Entry, Kept, List, Look, Review};
use crate::pypath::{collapse, normcase};
use crate::pyvalue::{self, Value, from_os, to_os};
use crate::server::{Answer, give_back_memory, read_review_id};
use crate::timers::Times;
use crate::{proof, records};

/// The header lines of every answer of these routes.
pub const HEADERS: &str =
    "Content-Security-Policy: default-src 'self'; frame-ancestors 'none'\r\nX-Frame-Options: DENY\r\n";
/// How often the projects are looked at while a main page is connected.
const LOOK: Duration = Duration::from_secs(2);
/// How long the read of a project takes before another thread is started for the
/// rest.
const SLOW: Duration = Duration::from_millis(100);
/// The most threads that read at once, those at a slow project apart.
const THREADS: usize = 4;
/// The most threads, those in a read over its limit apart.
const MOST_THREADS: usize = 8;
/// The longest a request for the list waits for the projects.
const ASK_LIMIT: Duration = Duration::from_secs(10);
/// How long a project is left alone after a look at it panicked.
const REST: Duration = Duration::from_secs(60);

fn refuse(status: u16) -> Answer {
    Answer { headers: HEADERS.to_string(), ..Answer::refusal(status) }
}

fn unreachable() -> Answer {
    Answer { headers: HEADERS.to_string(), ..Answer::unreachable() }
}

/// What becomes of a request.
pub enum Take {
    Answer(Answer),
    /// The answer comes from `run`.
    Wait,
    /// The connection is held open for a main page.
    Hold,
}

/// A route of the main page.
struct Route {
    /// The parts of its address after the first `/`, None where any part stands;
    /// the second is the token.
    parts: &'static [Option<&'static str>],
    /// Takes a request whose token is right, given the parts of its address.
    take: fn(&mut Home, Token, &[&str], Instant) -> Take,
}

const ROUTES: &[Route] = &[
    Route { parts: &[Some("home"), None, Some("list")], take: Home::ask_list },
    Route { parts: &[Some("home"), None, Some("events")], take: Home::open_events },
    Route { parts: &[Some("go"), None, None, None], take: Home::open_click },
];

impl Route {
    fn matches(&self, parts: &[&str]) -> bool {
        let is_same = |(held, part): (&Option<&str>, &&str)| held.is_none_or(|held| held == *part);
        self.parts.len() == parts.len() && self.parts.iter().zip(parts).all(is_same)
    }
}

/// What the server is to do.
pub enum Act {
    /// Sends the answer to each connection.
    Answer(Vec<Token>, Answer),
    /// Sends the text to each main page.
    Event(Vec<Token>, Arc<str>),
    /// Attaches the vault for the connection, whose answer `Click::answer` makes.
    Attach(Token, String),
}

/// A review of the browser that is being opened.
pub struct Click {
    pub vault: PathBuf,
    id: String,
    /// The port and the secret `serve.json` named before the attach.
    named: Option<(u16, String)>,
}

impl Click {
    /// The answer once the attach of the vault was answered with `status`;
    /// `served` is the port and the secret this service serves the project with.
    pub fn answer(&self, status: u16, served: Option<(u16, &str)>) -> Answer {
        let named = || self.named.as_ref().map(|(port, secret)| (*port, secret.as_str()));
        // 409: another live service has the project, the one its `serve.json` names.
        let service = if status == 409 { named() } else { served.filter(|_| status == 200) };
        let Some((port, secret)) = service else {
            return refuse(if status == 200 { 503 } else { status });
        };
        let (id, token) = (&self.id, proof::review_token(secret, &self.id));
        let headers = format!("{HEADERS}Location: http://127.0.0.1:{port}/r/{id}/{token}#first-question\r\n");
        Answer { headers, ..Answer::refusal(303) }
    }
}

/// What a click came to.
enum Opened {
    Attach(Click),
    /// The status to answer, and the reason for a person.
    Status(u16, String),
}

/// Work for a thread.
enum Task {
    /// Reads the list of the projects.
    List(List),
    Look {
        entry: Arc<Entry>,
        kept: Option<Box<Kept>>,
        thorough: bool,
    },
    Open {
        token: Token,
        project: Clicked,
        id: String,
    },
}

/// The project of a click.
enum Clicked {
    /// The project folder.
    Folder(PathBuf),
    /// The key in the list, which is to be read first.
    Key(List, String),
}

/// Whom a task is for.
#[derive(Clone, PartialEq)]
enum Of {
    List,
    /// The project of this key.
    Project(String),
    Click(Token),
}

/// What a task found, None when it panicked.
enum Found {
    List(Option<List>),
    Look(Option<Look>),
    Open(Option<Opened>),
}

/// A task at work.
struct Work {
    of: Of,
    /// The `.compass` folder it reads, or `projects.json`.
    place: PathBuf,
    progress: Arc<Progress>,
    since: Instant,
    /// Another thread does what this one would have done next.
    slow: bool,
    /// Its read is over the limit, and nobody waits for it.
    late: bool,
}

/// The tasks, those at work and what was found, which the loop and the threads
/// share.
#[derive(Default)]
struct Desk {
    tasks: VecDeque<Task>,
    work: Vec<Work>,
    /// Each with whether it was late.
    found: Vec<(Of, Found, bool)>,
    threads: usize,
}

fn lock(desk: &Mutex<Desk>) -> MutexGuard<'_, Desk> {
    desk.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Does the tasks until none is left, and wakes the loop after a read of the list
/// and when no task waits.
fn work_tasks(desk: &Mutex<Desk>, waker: &Waker) {
    loop {
        let (task, progress) = {
            let mut desk = lock(desk);
            let Some(task) = desk.tasks.pop_front() else {
                desk.threads -= 1;
                return;
            };
            let vault_of = |folder: &Path| folder.join(".compass");
            let (of, place) = match &task {
                Task::List(_) => (Of::List, PathBuf::from("projects.json")),
                Task::Look { entry, .. } => (Of::Project(entry.key.clone()), vault_of(&entry.folder)),
                Task::Open { token, project: Clicked::Folder(folder), .. } => (Of::Click(*token), vault_of(folder)),
                Task::Open { token, .. } => (Of::Click(*token), PathBuf::from("projects.json")),
            };
            let progress = Arc::new(Progress::default());
            let since = Instant::now();
            desk.work.push(Work { of, place, progress: Arc::clone(&progress), since, slow: false, late: false });
            (task, progress)
        };
        fault::follow(Arc::clone(&progress));
        fault::tick();
        let found = match task {
            Task::List(list) => Found::List(fault::guard(Context::Service, || list.read())),
            Task::Look { entry, kept, thorough } => {
                let context = Context::Project(entry.folder.join(".compass"));
                let look = || projects::look(&entry, kept.map(|kept| *kept), thorough);
                Found::Look(fault::guard(context, look))
            }
            Task::Open { project, id, .. } => {
                let folder = match project {
                    Clicked::Folder(folder) => Ok(folder),
                    Clicked::Key(list, key) => {
                        fault::guard(Context::Service, || find_folder(list, &key)).unwrap_or(Err(500))
                    }
                };
                Found::Open(match folder {
                    Ok(folder) => {
                        let vault = folder.join(".compass");
                        let mut desk = lock(desk);
                        if let Some(work) = desk.work.iter_mut().find(|work| Arc::ptr_eq(&work.progress, &progress)) {
                            work.place = vault.clone();
                        }
                        drop(desk);
                        let context = Context::Project(vault);
                        fault::guard(context, || open_review(&folder, id, &progress))
                    }
                    Err(status) => Some(Opened::Status(status, String::new())),
                })
            }
        };
        // The looks at the projects it adds wait for the list.
        let is_list = matches!(found, Found::List(_));
        let is_done = {
            let mut desk = lock(desk);
            if let Some(at) = desk.work.iter().position(|work| Arc::ptr_eq(&work.progress, &progress)) {
                let work = desk.work.swap_remove(at);
                desk.found.push((work.of, found, work.late));
            }
            desk.tasks.is_empty()
        };
        if is_done || is_list {
            let _ = waker.wake();
        }
    }
}

/// A listed project as the rounds know it.
#[derive(Default)]
struct Known {
    /// The project for the list; None until it was read.
    found: Option<projects::Found>,
    /// The project as it was read, which `found` is of.
    kept: Option<Box<Kept>>,
    /// Whether a look at it is waiting or at work.
    busy: bool,
    /// Whether that look is over its limit.
    late: bool,
    /// Until when it is left alone.
    rests: Option<Instant>,
}

/// A round under way.
struct Round {
    /// How many reads of the list it waits for, one after the other.
    lists: usize,
    /// The projects it has begun with.
    begun: HashSet<String>,
    /// The projects it waits for.
    awaited: HashSet<String>,
    /// Those of them whose look began before the round, and which it looks at
    /// once more.
    again: HashSet<String>,
    since: Instant,
    /// Whether the pages were sent the list before its end.
    told: bool,
}

/// A connected main page.
struct Page {
    /// The first round whose list is as new as the connection.
    round: u64,
    /// The version of the list it was sent, 0 for none.
    sent: u64,
}

pub struct Home {
    desk: Arc<Mutex<Desk>>,
    waker: Arc<Waker>,
    times: Times,
    list: List,
    /// Whether a read of the list waits for a thread or is at work.
    listing: bool,
    /// Whether that read is over its limit. The list stays as it was read before,
    /// and nobody waits for it.
    list_late: bool,
    known: HashMap<String, Known>,
    pages: HashMap<Token, Page>,
    /// The requests for the list, each with the first round that answers it.
    asked: Vec<(Token, u64)>,
    /// The clicks that wait: None until the review is found.
    clicks: HashMap<Token, Option<Click>>,
    /// The number of the latest round.
    round: u64,
    current: Option<Round>,
    /// When the next round of the connected pages is due.
    look_at: Option<Instant>,
    /// The event with the list as the pages were last sent it.
    event: Arc<str>,
    /// Counts the changes of `event`.
    version: u64,
    /// Whether something changed since `event` was made.
    changed: bool,
    /// Until when the process stays for the main page with no project served.
    stays: Option<Instant>,
}

impl Home {
    pub fn new(home: &Path, times: Times, waker: Arc<Waker>) -> Self {
        Self {
            desk: Arc::default(),
            waker,
            times,
            list: List::new(home),
            listing: false,
            list_late: false,
            known: HashMap::new(),
            pages: HashMap::new(),
            asked: Vec::new(),
            clicks: HashMap::new(),
            round: 0,
            current: None,
            look_at: None,
            event: Arc::default(),
            version: 0,
            changed: true,
            stays: None,
        }
    }

    /// Whether `path` is one of these routes.
    pub fn owns(path: &str) -> bool {
        let first = path.split('/').nth(1);
        first.is_some() && ROUTES.iter().any(|route| route.parts[0] == first)
    }

    /// Takes a request whose Host names this port when `is_local`. With `is_idle`,
    /// the process serves no project.
    pub fn take(&mut self, token: Token, request: &Request, is_local: bool, secret: &str, is_idle: bool) -> Take {
        let parts: Vec<&str> = request.path.split('/').skip(1).collect();
        let given = parts.get(1).copied().unwrap_or_default();
        if !is_local || !proof::same(given.as_bytes(), proof::page_token(secret).as_bytes()) {
            return Take::Answer(refuse(403));
        }
        if request.method != "GET" {
            return Take::Answer(refuse(405));
        }
        let now = Instant::now();
        if is_idle {
            self.stays = self.stays.max(Some(now + self.times.release));
        }
        match ROUTES.iter().find(|route| route.matches(&parts)) {
            Some(route) => (route.take)(self, token, &parts, now),
            None => Take::Answer(refuse(404)),
        }
    }

    fn ask_list(&mut self, token: Token, _: &[&str], _: Instant) -> Take {
        self.asked.push((token, self.round + 1));
        Take::Wait
    }

    fn open_events(&mut self, token: Token, _: &[&str], now: Instant) -> Take {
        self.pages.insert(token, Page { round: self.round + 1, sent: 0 });
        self.look_at = Some(now);
        Take::Hold
    }

    fn open_click(&mut self, token: Token, parts: &[&str], _: Instant) -> Take {
        let Some(id) = read_review_id(parts[3]) else {
            return Take::Answer(refuse(404));
        };
        let folder = self.list.find(parts[2]).map(|entry| entry.folder.clone());
        let vault = folder.as_ref().map(|folder| folder.join(".compass"));
        if lock(&self.desk).work.iter().any(|work| work.late && Some(&work.place) == vault.as_ref()) {
            return Take::Answer(unreachable());
        }
        let project = match folder {
            _ if self.list_late => return Take::Answer(unreachable()),
            _ if !self.list.is_current() => Clicked::Key(self.list.clone(), parts[2].to_string()),
            Some(folder) => Clicked::Folder(folder),
            None => return Take::Answer(refuse(404)),
        };
        let task = Task::Open { token, project, id };
        self.clicks.insert(token, None);
        lock(&self.desk).tasks.push_front(task);
        self.staff(THREADS);
        Take::Wait
    }

    /// The connection of `token` is closed.
    pub fn forget(&mut self, token: Token) {
        self.asked.retain(|(asking, _)| *asking != token);
        self.clicks.remove(&token);
        if self.pages.remove(&token).is_some() && self.pages.is_empty() {
            self.look_at = None;
            self.stay_for_page();
        }
    }

    /// Has the process stay for the time that a page takes to load again.
    pub fn stay_for_page(&mut self) {
        self.stays = self.stays.max(Some(Instant::now() + self.times.watch));
    }

    /// The connections that wait for an answer or are held open for a page.
    pub fn connections(&self) -> Vec<Token> {
        let asked = self.asked.iter().map(|&(token, _)| token);
        asked.chain(self.pages.keys().copied()).chain(self.clicks.keys().copied()).collect()
    }

    /// The click of `token` whose project is being attached.
    pub fn take_click(&mut self, token: Token) -> Option<Click> {
        self.clicks.get(&token)?.as_ref()?;
        self.clicks.remove(&token).flatten()
    }

    /// Whether the process is to stay for these routes with no project served.
    pub fn holds(&self) -> bool {
        self.stays.is_some() || !self.pages.is_empty() || !self.asked.is_empty() || !self.clicks.is_empty()
    }

    /// Does what is due. `is_behind` tells a page that has yet to take what it
    /// was sent, which is sent no more until it has. What the server is to do goes
    /// to `acts`, which holds what was found before a panic too.
    pub fn run(&mut self, now: Instant, is_behind: impl Fn(Token) -> bool, acts: &mut Vec<Act>) {
        if self.stays.is_some_and(|until| until <= now) {
            self.stays = None;
        }
        self.take_found(now, acts);
        self.take_late(now, acts);
        loop {
            if let Some(current) = &mut self.current {
                let waited = now.saturating_duration_since(current.since);
                let is_read = current.awaited.is_empty() && current.lists == 0;
                if !is_read && waited < READ_LIMIT {
                    return;
                }
                let is_asked = self.asked.iter().any(|&(_, first)| first <= self.round);
                if !is_read && is_asked && waited < ASK_LIMIT {
                    if !mem::replace(&mut current.told, true) {
                        self.tell_pages(&is_behind, acts);
                    }
                    return;
                }
                self.current = None;
                let is_news = self.changed;
                self.tell_pages(&is_behind, acts);
                self.answer_asked(acts);
                if is_news {
                    // What the reading of the projects took.
                    give_back_memory();
                }
            }
            if self.asked.is_empty() && self.look_at.is_none_or(|at| at > now) {
                return;
            }
            self.start_round(now);
        }
    }

    /// When there is next something to do that no thread wakes the loop for.
    pub fn next_due(&self, now: Instant) -> Option<Instant> {
        let round = match &self.current {
            Some(current) => Some(current.since + if current.told { ASK_LIMIT } else { READ_LIMIT }),
            None => self.look_at,
        };
        let desk = lock(&self.desk);
        let limits = desk.work.iter().filter(|work| !work.late).map(|work| {
            let limit = now + work.progress.time_left();
            if work.slow { limit } else { limit.min(work.since + SLOW) }
        });
        limits.chain(round).chain(self.stays).min()
    }

    /// Starts threads until `most` work or each waiting task has one. A thread at
    /// a slow project counts only towards `MOST_THREADS`.
    fn staff(&self, most: usize) {
        let mut desk = lock(&self.desk);
        let slow = desk.work.iter().filter(|work| work.slow).count();
        let late = desk.work.iter().filter(|work| work.late).count();
        let wanted = most.min(desk.tasks.len() + desk.work.len() - slow);
        while desk.threads - slow < wanted && desk.threads - late < MOST_THREADS {
            let (of, waker) = (Arc::clone(&self.desk), Arc::clone(&self.waker));
            let work = move || work_tasks(&of, &waker);
            if let Err(error) = fault::spawn("main page", STACK, Box::new(work)) {
                fault::report(&format!("main page: {error}"));
                if desk.threads == 0 {
                    // No thread is there to do the tasks, so each has failed.
                    for task in mem::take(&mut desk.tasks) {
                        desk.found.push(match task {
                            Task::List(_) => (Of::List, Found::List(None), false),
                            Task::Look { entry, .. } => (Of::Project(entry.key.clone()), Found::Look(None), false),
                            Task::Open { token, .. } => (Of::Click(token), Found::Open(None), false),
                        });
                    }
                    let _ = self.waker.wake();
                }
                return;
            }
            desk.threads += 1;
        }
    }

    /// Takes what the threads found.
    fn take_found(&mut self, now: Instant, acts: &mut Vec<Act>) {
        let found = mem::take(&mut lock(&self.desk).found);
        for (of, found, late) in found {
            match (of, found) {
                (Of::List, Found::List(list)) => self.take_list(list, now),
                (Of::Project(key), Found::Look(look)) => self.take_look(key, look, late, now),
                (Of::Click(token), Found::Open(opened)) if !late && self.clicks.contains_key(&token) => {
                    let (status, body) = match opened {
                        Some(Opened::Attach(click)) => {
                            acts.push(Act::Attach(token, from_os(click.vault.as_os_str())));
                            self.clicks.insert(token, Some(click));
                            continue;
                        }
                        Some(Opened::Status(status, body)) => (status, body),
                        None => (500, String::new()),
                    };
                    self.clicks.remove(&token);
                    acts.push(Act::Answer(vec![token], Answer { body: body.into(), ..refuse(status) }));
                }
                _ => {}
            }
        }
    }

    fn take_look(&mut self, key: String, look: Option<Look>, late: bool, now: Instant) {
        let again = self.current.as_mut().is_some_and(|current| {
            current.awaited.remove(&key);
            current.again.remove(&key)
        });
        let Some(known) = self.known.get_mut(&key) else {
            return;
        };
        known.busy = false;
        known.late = false;
        if late {
            // It was listed as not reachable, and the next look reads it anew.
            return;
        }
        let found = match look {
            Some(look) => {
                known.kept = look.kept.map(Box::new);
                look.found
            }
            None => {
                known.rests = Some(now + REST);
                Some(projects::Found::unreachable())
            }
        };
        if found.is_some() {
            known.found = found;
            self.changed = true;
        }
        if again
            && known.rests.is_none_or(|until| until <= now)
            && let (Some(entry), Some(current)) = (self.list.find(&key), &mut self.current)
        {
            known.busy = true;
            let (entry, kept) = (Arc::clone(entry), known.kept.take());
            lock(&self.desk).tasks.push_back(Task::Look { entry, kept, thorough: true });
            current.awaited.insert(key);
            self.staff(THREADS);
        }
    }

    /// Starts threads beside those at a slow project, and gives up the reads that
    /// are over their limit.
    fn take_late(&mut self, now: Instant, acts: &mut Vec<Act>) {
        let mut is_slow = false;
        let mut late = Vec::new();
        for work in lock(&self.desk).work.iter_mut().filter(|work| !work.late) {
            if !work.slow && now.saturating_duration_since(work.since) >= SLOW {
                work.slow = true;
                is_slow = true;
            }
            if work.slow && work.progress.time_left().is_zero() {
                work.late = true;
                work.progress.abandoned.store(true, Ordering::Release);
                late.push((work.of.clone(), work.place.clone()));
            }
        }
        if is_slow || !late.is_empty() {
            self.staff(THREADS);
        }
        for (of, place) in late {
            fault::report(&format!("{}: not reachable for the main page", place.display()));
            match of {
                Of::Click(token) => {
                    if self.clicks.remove(&token).is_some() {
                        acts.push(Act::Answer(vec![token], unreachable()));
                    }
                }
                Of::List => {
                    self.list_late = true;
                    if let Some(current) = &mut self.current {
                        current.lists = 0;
                    }
                }
                Of::Project(key) => {
                    if let Some(current) = &mut self.current {
                        current.awaited.remove(&key);
                        current.again.remove(&key);
                    }
                    if let Some(known) = self.known.get_mut(&key) {
                        known.late = true;
                        known.found = Some(projects::Found::unreachable());
                        self.changed = true;
                    }
                }
            }
        }
    }

    fn start_round(&mut self, now: Instant) {
        self.round += 1;
        self.look_at = (!self.pages.is_empty()).then(|| now + LOOK);
        let lists = if self.list_late {
            0
        } else if self.listing {
            // A request is for the list as it is after the request.
            1 + usize::from(!self.asked.is_empty())
        } else {
            usize::from(!self.list.is_current())
        };
        self.current = Some(Round {
            lists,
            begun: HashSet::new(),
            awaited: HashSet::new(),
            again: HashSet::new(),
            since: now,
            told: false,
        });
        if lists > 0 && !self.listing {
            self.read_list();
        }
        self.begin_looks(now);
    }

    /// Has a thread read the list.
    fn read_list(&mut self) {
        self.listing = true;
        lock(&self.desk).tasks.push_front(Task::List(self.list.clone()));
        self.staff(THREADS);
    }

    /// Takes the list as a thread read it, None when that panicked.
    fn take_list(&mut self, list: Option<List>, now: Instant) {
        self.listing = false;
        self.list_late = false;
        if let Some(list) = list {
            self.changed |= list.entries != self.list.entries;
            self.list = list;
        }
        let Some(current) = &mut self.current else {
            return;
        };
        current.awaited.retain(|key| self.list.find(key).is_some());
        current.lists = current.lists.saturating_sub(1);
        if current.lists > 0 {
            self.read_list();
        }
        self.begin_looks(now);
    }

    /// Begins the looks of the round at the listed projects it has not begun with.
    fn begin_looks(&mut self, now: Instant) {
        let Some(Round { begun, awaited, again, .. }) = &mut self.current else {
            return;
        };
        let list = &self.list;
        self.known.retain(|key, known| known.busy || list.find(key).is_some());
        let mut unread = 0;
        let thorough = !self.asked.is_empty();
        {
            let mut desk = lock(&self.desk);
            for entry in &self.list.entries {
                fault::inject::at_main_page(&entry.folder);
                if !begun.insert(entry.key.clone()) {
                    continue;
                }
                let known = self.known.entry(entry.key.clone()).or_default();
                if known.busy && !known.late && thorough {
                    // A request is for the project as it is after the request.
                    awaited.insert(entry.key.clone());
                    again.insert(entry.key.clone());
                }
                if known.busy || known.rests.is_some_and(|until| until > now) {
                    continue;
                }
                known.busy = true;
                let kept = known.kept.take();
                unread += usize::from(kept.is_none());
                desk.tasks.push_back(Task::Look { entry: Arc::clone(entry), kept, thorough });
                awaited.insert(entry.key.clone());
            }
        }
        // Projects read before take one thread a moment.
        self.staff(if unread > 1 { THREADS } else { 1 });
    }

    /// Sends the list to the pages that have not had it as it is.
    fn tell_pages(&mut self, is_behind: &impl Fn(Token) -> bool, acts: &mut Vec<Act>) {
        if self.pages.is_empty() || !self.list.is_read {
            return;
        }
        if mem::take(&mut self.changed) {
            let mut event = String::with_capacity(self.event.len() + 1024);
            event.push_str("data: ");
            self.format_list(&mut event, false);
            event.push_str("\n\n");
            if *event != *self.event {
                self.event = event.into();
                self.version += 1;
            }
        }
        let (round, version) = (self.round, self.version);
        let mut told = Vec::new();
        for (&token, page) in &mut self.pages {
            if page.round <= round && page.sent != version && !is_behind(token) {
                page.sent = version;
                told.push(token);
            }
        }
        if !told.is_empty() {
            acts.push(Act::Event(told, Arc::clone(&self.event)));
        }
    }

    /// Answers the requests for the list that this round is for.
    fn answer_asked(&mut self, acts: &mut Vec<Act>) {
        let round = self.round;
        let mut asking = Vec::new();
        self.asked.retain(|&(token, first)| {
            let is_answered = first <= round;
            if is_answered {
                asking.push(token);
            }
            !is_answered
        });
        if !asking.is_empty() {
            let answer = if self.list.is_read {
                let mut list = String::new();
                self.format_list(&mut list, true);
                Answer { headers: HEADERS.into(), ..Answer::json(list) }
            } else {
                unreachable()
            };
            acts.push(Act::Answer(asking, answer));
        }
    }

    /// Appends the list as JSON. A project that is still being read is in it as it was
    /// known, or with `is_new` as not reachable.
    fn format_list(&self, out: &mut String, is_new: bool) {
        let unknown = if is_new { projects::Found::unreachable() } else { projects::Found::unread() };
        let find = |entry: &Entry| {
            let known = self.known.get(&entry.key).filter(|known| !(is_new && known.busy));
            known.and_then(|known| known.found.as_ref()).unwrap_or(&unknown)
        };
        let found: Vec<_> = self.list.entries.iter().map(|entry| (&**entry, find(entry))).collect();
        projects::write_projects(out, &found);
    }
}

/// The folder of the project `key` by the list as it is now, or the status to
/// answer.
fn find_folder(list: List, key: &str) -> Result<PathBuf, u16> {
    let list = list.read();
    let missing = if list.is_read && !list.is_held { 404 } else { 503 };
    list.find(key).map(|entry| entry.folder.clone()).ok_or(missing)
}

/// Finds the review `id` of the project at `folder`, and opens it when it is
/// one of an editor.
fn open_review(folder: &Path, id: String, progress: &Progress) -> Opened {
    let review = match projects::find_review(folder, &id) {
        Ok(Some(review)) => review,
        found => return Opened::Status(if found.is_ok() { 404 } else { 503 }, String::new()),
    };
    let launch = match review.surface.as_str() {
        "obsidian" => find_obsidian_link(&review).map(Launch::Link),
        "vscode" => Ok(Launch::Editor("code", review.vault.clone())),
        "cursor" => Ok(Launch::Editor("cursor", review.vault.clone())),
        _ => {
            let named = review.info.port.zip(review.info.secret);
            return Opened::Attach(Click { vault: review.vault, id, named });
        }
    };
    fault::tick();
    // A click that was answered as not reachable opens nothing later.
    if progress.abandoned.load(Ordering::Acquire) {
        return Opened::Status(503, String::new());
    }
    match launch.and_then(|launch| launch.open(&review.vault)) {
        Ok(()) => Opened::Status(204, String::new()),
        Err(reason) => Opened::Status(500, reason),
    }
}

// -- the editors --------------------------------------------------------------

/// Obsidian's list of its vaults, by the rules of `obsidian_config_path` in
/// `review_surfaces/obsidian.py`.
fn find_obsidian_config() -> Option<PathBuf> {
    let named = |name: &str| env::var_os(name).filter(|value| !value.is_empty()).map(PathBuf::from);
    if let Some(path) = named("COMPASS_OBSIDIAN_CONFIG") {
        return Some(path);
    }
    let base = if cfg!(windows) {
        named("APPDATA").or_else(|| Some(env::home_dir()?.join("AppData").join("Roaming")))
    } else if cfg!(target_os = "macos") {
        env::home_dir().map(|home| home.join("Library").join("Application Support"))
    } else {
        named("XDG_CONFIG_HOME").or_else(|| Some(env::home_dir()?.join(".config")))
    };
    Some(base?.join("obsidian").join("obsidian.json"))
}

/// `text` with every byte but letters, digits and `_.-~` as `%XX`.
fn quote(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"_.-~".contains(&byte) {
            out.push(char::from(byte));
        } else {
            // Writing into a `String` cannot fail.
            let _ = write!(out, "%{byte:02X}");
        }
    }
    out
}

/// The link that has the Compass Review plugin of Obsidian show the review at
/// its first question, or why there is none.
fn find_obsidian_link(review: &Review) -> Result<String, String> {
    let holds_settings = |path: &&Path| {
        fault::tick();
        path.join(".obsidian").is_dir()
    };
    let root = review.vault.ancestors().find(holds_settings).ok_or("no Obsidian vault holds the project")?;
    let config = find_obsidian_config().and_then(|path| records::read_text(&path).ok().flatten());
    let config = config.as_deref().and_then(pyvalue::loads);
    let form = |path: &Path| normcase(collapse(path, true).as_os_str());
    let Some(Value::Dict(vaults)) = config.as_ref().and_then(|config| config.get("vaults")) else {
        return Err("Obsidian lists no vault".into());
    };
    let is_root = |vault: &&Value| {
        let path = vault.get("path").and_then(Value::as_str);
        path.is_some_and(|path| form(Path::new(&to_os(path))) == form(root))
    };
    let vault = vaults.iter().filter(|(_, vault)| is_root(vault)).map(|(id, _)| id).min();
    let vault = vault.ok_or("Obsidian does not list the project's vault")?;
    let inside = review.request.strip_prefix(root).map_err(|_| "the review is outside the Obsidian vault")?;
    let request: Vec<String> = inside.iter().map(|part| part.to_string_lossy().into_owned()).collect();
    let (vault, request) = (quote(vault), quote(&request.join("/")));
    Ok(format!("obsidian://compass-review?vault={vault}&request={request}&at=first-question"))
}

/// A window to open.
enum Launch {
    /// A link, for the program the system has for it.
    Link(String),
    /// The editor of this command, on the folder that holds this vault.
    Editor(&'static str, PathBuf),
}

impl Launch {
    /// Opens the window on a thread of its own, or records it where launches
    /// are turned off for the project of `vault`. The error says why there is
    /// nothing to open.
    fn open(self, vault: &Path) -> Result<(), String> {
        if let Some(record) = find_launch_record(vault) {
            let line = format!("{}\n", self.name().replace('\n', " "));
            let file = OpenOptions::new().append(true).create(true).open(record);
            if let Err(error) = file.and_then(|mut file| file.write_all(line.as_bytes())) {
                fault::report(&format!("launch record: {error}"));
            }
            return Ok(());
        }
        let program = match &self {
            Launch::Link(_) => PathBuf::new(),
            Launch::Editor(command, _) => {
                find_program(command).ok_or_else(|| format!("`{command}` is not on the PATH"))?
            }
        };
        let work = move || {
            let done = fault::guard(Context::Service, || match &self {
                Launch::Link(link) => open_link(link),
                Launch::Editor(_, vault) => {
                    let mut command = Command::new(program);
                    command.arg(vault.parent().unwrap_or(vault));
                    run(command)
                }
            });
            if let Some(Err(error)) = done {
                fault::report(&format!("editor: {error}"));
            }
        };
        fault::spawn("open", fault::WIDE_STACK, Box::new(work)).map(|_| ()).map_err(|error| error.to_string())
    }

    /// What the record of refused launches says of it.
    fn name(&self) -> String {
        match self {
            Launch::Link(link) => link.clone(),
            Launch::Editor(command, vault) => format!("{command} {}", vault.parent().unwrap_or(vault).display()),
        }
    }
}

/// The file that records each launch in place of opening it, which
/// `COMPASS_NO_LAUNCH` names for the projects under a temporary folder.
fn find_launch_record(vault: &Path) -> Option<OsString> {
    let record = env::var_os("COMPASS_NO_LAUNCH").filter(|record| !record.is_empty())?;
    let form = |path: &Path| PathBuf::from(normcase(path.as_os_str()));
    let named = ["TMPDIR", "TEMP", "TMP"].into_iter().filter_map(env::var_os).map(PathBuf::from);
    let mut folders = named.chain([env::temp_dir()]).filter_map(|folder| resolve(&folder));
    folders.any(|folder| form(vault).starts_with(form(&folder))).then_some(record)
}

/// The program that `command` runs, by the PATH.
fn find_program(command: &str) -> Option<PathBuf> {
    let endings: &[&str] = if cfg!(windows) { &[".exe", ".cmd", ".bat"] } else { &[""] };
    let is_program = |path: &PathBuf| {
        #[cfg(unix)]
        let runs = |held: std::fs::Metadata| std::os::unix::fs::PermissionsExt::mode(&held.permissions()) & 0o111 != 0;
        #[cfg(not(unix))]
        let runs = |_| true;
        path.is_absolute() && path.is_file() && path.metadata().is_ok_and(runs)
    };
    let folders = env::var_os("PATH")?;
    env::split_paths(&folders)
        .flat_map(|folder| endings.iter().map(move |ending| folder.join(format!("{command}{ending}"))))
        .find(is_program)
}

/// Runs `command` to its end, with no input, no output and no console window.
fn run(mut command: Command) -> io::Result<()> {
    #[cfg(windows)]
    {
        use windows_sys::Win32::System::Threading::CREATE_NO_WINDOW;
        std::os::windows::process::CommandExt::creation_flags(&mut command, CREATE_NO_WINDOW);
    }
    #[cfg(unix)]
    std::os::unix::process::CommandExt::process_group(&mut command, 0);
    let status = command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status()?;
    if status.success() { Ok(()) } else { Err(io::Error::other(format!("it ended with {status}"))) }
}

/// Hands `link` to the program the system has for it.
#[cfg(windows)]
fn open_link(link: &str) -> io::Result<()> {
    use std::ptr::{null, null_mut};

    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

    let link: Vec<u16> = link.encode_utf16().chain([0]).collect();
    // SAFETY: `link` ends in NUL and outlives the call; every other pointer may be null.
    let done = unsafe { ShellExecuteW(null_mut(), null(), link.as_ptr(), null(), null(), SW_SHOWNORMAL) };
    // A value up to 32 is an error.
    if done as usize > 32 { Ok(()) } else { Err(io::Error::last_os_error()) }
}

#[cfg(not(windows))]
fn open_link(link: &str) -> io::Result<()> {
    let mut command = Command::new(if cfg!(target_os = "macos") { "open" } else { "xdg-open" });
    command.arg(link);
    run(command)
}
