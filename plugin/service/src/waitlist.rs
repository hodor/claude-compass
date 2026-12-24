//! The list of the reviews of a project that wait on the human, with its
//! versions and changes, as `ReviewIndex` of `reviewindex.py` keeps it.

use std::cmp;
use std::collections::{HashSet, VecDeque};
use std::ffi::{OsStr, OsString};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::{fs, io, mem};

use crate::fault;
use crate::order;
use crate::print;
use crate::pyvalue::{Value, loads, write_string};
use crate::server::read_review_id;
use crate::status::open_at;
use crate::waiting::{
    Filed, Files, Listing, Meta, Project, Request, Waiting, compare_waiting, find_key, format_list, stem_of,
};

/// The most reviews sent at once, as `WAITING_SHOWN` of `web.py`.
pub const SHOWN: usize = 20;
/// The changes kept for a page that asks what changed since it was drawn.
const HISTORY: usize = 4096;
/// The fewest pages of one folder that are looked at by listing the folder.
const PAGES_LISTED: usize = 8;
/// The most entries of a folder listed for each of its pages.
const ENTRIES_PER_PAGE: usize = 16;

/// The highest version a list of this process had. A new list starts above it,
/// so no version of a list that was dropped is ever a current one.
static LAST_VERSION: AtomicU64 = AtomicU64::new(0);

/// One review of the folder as it was last judged.
struct Held {
    /// The key of the review, as `Filed` has it.
    key: u64,
    /// The print of its files, 0 when one of them could not be read.
    print: u64,
    request: Option<Arc<Request>>,
    /// None for a review that does not wait.
    waiting: Option<Arc<Waiting>>,
    /// The pages whose questions decide whether it waits.
    pages: Files,
    /// When time alone takes it off the list, in seconds since the epoch.
    ends: Option<f64>,
    /// Whether it has to be judged again.
    is_due: bool,
}

/// The waiting list of one project, kept between the jobs of its read lane.
/// `catch_up` builds it.
#[derive(Default)]
pub struct WaitingList {
    /// Newest request first.
    reviews: Vec<Arc<Waiting>>,
    /// Counts from the clock in milliseconds, one more for each review that
    /// joins, leaves, or takes another title or time; 0 before the list is built.
    version: u64,
    /// The review that each of the last versions changed.
    history: VecDeque<(u64, Arc<str>)>,
    /// The review folder as it was before it was listed, None when it has to be
    /// listed again.
    folder: Option<Option<Meta>>,
    /// Every review of the folder, in the order of its listing.
    held: Vec<Held>,
    /// Whether the review folder could not be listed at the last look.
    is_unlisted: bool,
    /// Whether a file could not be read at the last look.
    is_unread: bool,
}

impl WaitingList {
    pub fn version(&self) -> u64 {
        self.version
    }

    /// Whether the last look failed, so that a change of the folder may be missing.
    pub fn is_unlisted(&self) -> bool {
        self.is_unlisted
    }

    /// Whether a file was kept from being read at the last look, so that a review
    /// may stand in the list as it was before.
    pub fn is_unread(&self) -> bool {
        self.is_unread
    }

    /// Takes in what changed, and says whether the list did. With `is_watched`,
    /// for a folder whose changes `take_changes` hears of, the folder is listed
    /// only when its time or a page's differs, or a review's time has passed.
    pub fn catch_up(&mut self, project: &mut Project, is_watched: bool) -> bool {
        let is_current = is_watched
            && self.folder.is_some_and(|folder| folder == Meta::look(project.review_folder()))
            && !self.mark_stale(project.now());
        !is_current && self.list_again(project, [].into_iter()).is_ok_and(|(_, is_news)| is_news)
    }

    /// Takes in the files `names` of the review folder, which its watch names,
    /// and says whether the list changed. An empty name stands for any file whose
    /// time or size differs.
    pub fn take_changes<'n>(&mut self, project: &mut Project, names: impl Iterator<Item = &'n str>) -> bool {
        let mut names = names.filter(|name| name.is_empty() || find_key(name).is_some()).peekable();
        (names.peek().is_some() || self.version == 0 || self.is_unlisted)
            && self.list_again(project, names).is_ok_and(|(_, is_news)| is_news)
    }

    /// Lists the review folder and takes in what differs, with the files `names`
    /// whether they do or not. Gives the listing, and whether the list changed. A
    /// folder that cannot be listed now leaves the list as it is until a later look.
    pub fn list_again<'n>(
        &mut self,
        project: &mut Project,
        names: impl Iterator<Item = &'n str>,
    ) -> io::Result<(Listing, bool)> {
        self.mark_stale(project.now());
        for name in names {
            let key = find_key(name);
            self.held.iter_mut().filter(|held| Some(held.key) == key).for_each(|held| held.is_due = true);
            project.forget([name].into_iter());
        }
        // Looked at first, so that a change during the reading shows.
        let folder = Meta::look(project.review_folder());
        let listing = project.list_folder();
        self.is_unlisted = listing.is_err();
        let listing = listing.inspect_err(|_| self.folder = None)?;
        let is_settled = folder.is_none_or(Meta::is_settled);
        let before = self.version;
        let is_whole = self.judge_again(project, &listing);
        self.is_unread = !is_whole;
        self.folder = (is_whole && is_settled).then_some(folder);
        Ok((listing, self.version != before))
    }

    /// Marks the reviews whose time has passed at `now`, or with a page that
    /// differs, and says whether there are any.
    fn mark_stale(&mut self, now: f64) -> bool {
        let pages: Vec<_> = self.held.iter().flat_map(|held| held.pages.iter().map(|page| (held.key, page))).collect();
        let mut stale: Vec<u64> = Vec::new();
        for pages in pages.chunk_by(|(_, (a, _)), (_, (b, _))| a.parent() == b.parent()) {
            let names = pages.iter().filter_map(|(_, (path, _))| path.file_name()).collect();
            let listed = pages[0].1.0.parent().map(|folder| list_pages(folder, names)).unwrap_or_default();
            for (key, (path, meta)) in pages {
                let at = path.file_name().and_then(|name| listed.binary_search_by(|(held, _)| (*held).cmp(name)).ok());
                if at.and_then(|at| listed[at].1).or_else(|| Meta::look(path)) != *meta {
                    stale.push(*key);
                }
            }
        }
        for held in &mut self.held {
            held.is_due |= held.ends.is_some_and(|end| end <= now) || stale.contains(&held.key);
        }
        self.held.iter().any(|held| held.is_due)
    }

    /// Judges the reviews that are due, those whose files differ in `listing`, and
    /// those that list a document with one whose request is another or gone. Says
    /// whether every file could be read.
    fn judge_again(&mut self, project: &mut Project, listing: &Listing) -> bool {
        let clock = (project.now() * 1000.0) as u64;
        let mut reader = project.read(listing);
        let found = listing.reviews();
        let mut former = mem::take(&mut self.held).into_iter();
        self.held.reserve_exact(found.len());
        let mut gone: Vec<Held> = Vec::new();
        // The requests that came or went.
        let mut differing: Vec<Arc<Request>> = Vec::new();
        for &Filed { key, print, request } in &found {
            // Both are in the order of a listing, so those passed over are gone.
            let mut last = former.as_slice().iter().position(|held| held.key == key).and_then(|at| {
                gone.extend(former.by_ref().take(at));
                former.next()
            });
            if let Some(last) = last.take_if(|last| last.print == print && !last.is_due) {
                self.held.push(last);
                continue;
            }
            let was_whole = mem::replace(&mut reader.is_whole, true);
            let request = request.and_then(|name| reader.request(name));
            let print = if reader.is_whole { print } else { 0 };
            reader.is_whole &= was_whole;
            let (last, waiting) = last.map_or((None, None), |last| (last.request, last.waiting));
            if last.as_ref().map(Arc::as_ptr) != request.as_ref().map(Arc::as_ptr) {
                differing.extend(last.into_iter().chain(request.clone()));
            }
            self.held.push(Held { key, print, request, waiting, pages: Files::new(), ends: None, is_due: true });
        }
        gone.extend(former);
        if self.version > 0 && gone.is_empty() && !self.held.iter().any(|held| held.is_due) {
            return true;
        }
        let differing = differing.into_iter().chain(gone.into_iter().filter_map(|held| held.request));
        let mut documents: Vec<OsString> = Vec::new();
        for request in differing.filter(|_| self.version > 0) {
            documents.extend(reader.keys(&request).iter().flatten().cloned());
        }
        order::sort(&mut documents);
        for held in self.held.iter_mut().filter(|held| !documents.is_empty() && !held.is_due) {
            let is_touched = |request: &Arc<Request>| {
                reader.keys(request).iter().flatten().any(|document| documents.binary_search(document).is_ok())
            };
            held.is_due = held.request.as_ref().is_some_and(is_touched);
        }

        for (Filed { request, .. }, held) in found.iter().zip(&mut self.held).filter(|(_, held)| held.is_due) {
            let Some(name) = request else {
                held.waiting = None;
                continue;
            };
            reader.is_read = true;
            let judged = reader.judge(name);
            // With an answer or a page that could not be read, it stays as it was.
            if !reader.is_read {
                held.print = 0;
            } else {
                held.waiting = judged.waiting.filter(|review| *review.id == *stem_of(name)).map(Arc::new);
            }
            (held.pages, held.ends) = (judged.pages, judged.ends);
        }
        let is_whole = reader.is_whole;
        self.held.iter_mut().for_each(|held| held.is_due = false);
        reader.forget_removed();
        self.take_list(clock);
        is_whole
    }

    /// Makes the list from the reviews that wait, with a version for each that
    /// differs.
    fn take_list(&mut self, clock: u64) {
        let mut reviews: Vec<_> = self.held.iter().filter_map(|held| held.waiting.clone()).collect();
        order::sort_by(&mut reviews, |a, b| compare_waiting(a, b));
        let former = mem::replace(&mut self.reviews, reviews);
        if self.version == 0 {
            self.version = clock.max(LAST_VERSION.load(Ordering::Relaxed) + 1);
        } else {
            let mut changed: Vec<Arc<str>> = Vec::new();
            // Both are in the order of `compare_waiting`.
            let (mut old, mut new) = (former.iter().peekable(), self.reviews.iter().peekable());
            loop {
                let order = match (old.peek(), new.peek()) {
                    (Some(old), Some(new)) => compare_waiting(old, new),
                    (Some(_), None) => cmp::Ordering::Less,
                    (None, Some(_)) => cmp::Ordering::Greater,
                    (None, None) => break,
                };
                let review = if order.is_le() { old.next() } else { new.next() };
                if order.is_eq() {
                    new.next();
                } else if let Some(review) = review
                    && let Err(at) = changed.binary_search(&review.id)
                {
                    changed.insert(at, Arc::clone(&review.id));
                }
            }
            for id in changed {
                self.version += 1;
                if self.history.len() == HISTORY {
                    self.history.pop_front();
                }
                self.history.push_back((self.version, id));
            }
        }
        LAST_VERSION.fetch_max(self.version, Ordering::Relaxed);
    }

    /// `SHOWN` of the reviews but `own`, from the place `offset`.
    pub fn list(&self, own: Option<&str>, offset: usize) -> Vec<&Waiting> {
        let others = self.reviews.iter().map(|review| &**review).filter(|review| Some(&*review.id) != own);
        others.skip(offset).take(SHOWN).collect()
    }

    /// How many reviews but `own` wait.
    pub fn count(&self, own: Option<&str>) -> usize {
        self.reviews.iter().filter(|review| Some(&*review.id) != own).count()
    }

    /// What a bar of the review `own` that was drawn with the version `seen` has
    /// to change, as the JSON object `{"seen", "reset", "count", "add",
    /// "remove"}`; None when it stands.
    ///
    /// With `reset`, `add` is the start of the whole list. A change of more reviews
    /// than a bar shows is a reset. A review that leaves, or joins below the newest,
    /// sends that start in `add` too, so a bar holds the newest in their order.
    pub fn format_news(&self, seen: u64, own: Option<&str>) -> Option<String> {
        if seen == self.version {
            return None;
        }
        let newest = self.list(own, 0);
        let oldest = self.history.front().map_or(self.version + 1, |(at, _)| *at);
        let since = self.history.iter().rev().take_while(|(at, _)| *at > seen);
        let mut changed = HashSet::new();
        // The newest change first.
        let mut left: Vec<&str> = since.map(|(_, id)| &**id).filter(|id| changed.insert(*id)).collect();
        let mut add: Vec<&Waiting> =
            self.reviews.iter().map(|review| &**review).filter(|review| changed.remove(&*review.id)).collect();
        left.retain(|id| changed.contains(id));
        let is_reset = seen > self.version || seen + 1 < oldest || add.len() > SHOWN;
        if is_reset {
            add = newest;
            left.clear();
        } else {
            add.retain(|review| Some(&*review.id) != own);
            let is_start = add.iter().zip(&newest).all(|(a, b)| a.id == b.id);
            if !left.is_empty() || !is_start {
                add.retain(|review| newest.iter().all(|held| held.id != review.id));
                add.splice(0..0, newest);
            }
        }
        add.retain(|review| is_listed(&review.id));
        left.retain(|id| Some(*id) != own);
        if add.is_empty() && left.is_empty() && !is_reset {
            return None;
        }
        Some(format!(
            "{{\"seen\":{},\"reset\":{is_reset},\"count\":{},\"add\":{},\"remove\":{}}}",
            self.version,
            self.count(own),
            format_pairs(&add),
            format_list(&left, |out, id| write_string(out, id)),
        ))
    }
}

/// The size and time of each of the files `names` of `folder` that the listing
/// of the folder gives, in the order of the names. A file looked at alone is
/// opened for it, and one that is listed is not. None for a link and for one that
/// the listing does not hold by that name.
fn list_pages<'n>(folder: &Path, names: Vec<&'n OsStr>) -> Vec<(&'n OsStr, Option<Meta>)> {
    if !cfg!(windows) || names.len() < PAGES_LISTED {
        return Vec::new();
    }
    let most = names.len() * ENTRIES_PER_PAGE;
    let mut found: Vec<(&OsStr, Option<Meta>)> = names.into_iter().map(|name| (name, None)).collect();
    order::sort_by(&mut found, |a, b| a.0.cmp(b.0));
    found.dedup_by(|a, b| a.0 == b.0);
    fault::tick();
    for entry in fs::read_dir(folder).into_iter().flatten().take(most).filter_map(Result::ok) {
        fault::tick();
        if let Ok(at) = found.binary_search_by(|(name, _)| (*name).cmp(&entry.file_name()))
            && entry.file_type().is_ok_and(|kind| kind.is_file())
        {
            found[at].1 = entry.metadata().ok().map(|metadata| Meta::of(&metadata));
        }
    }
    found
}

/// Whether an address can hold the review id `id`; a bar links to no other.
pub fn is_listed(id: &str) -> bool {
    read_review_id(id).is_some_and(|read| read == id)
}

/// `reviews` as the JSON array `[[id, title]]`.
pub fn format_pairs(reviews: &[&Waiting]) -> String {
    format_list(reviews, |out, review| {
        out.push('[');
        write_string(out, &review.id);
        out.push(',');
        write_string(out, &review.title);
        out.push(']');
    })
}

/// `parity waitlist <vault> --now <seconds>`: answers each line of the standard
/// input, a command as a JSON array, from one waiting list.
pub fn answer_commands(args: &[OsString]) -> Option<io::Result<()>> {
    let mut project = open_at(args)?;
    let mut list = WaitingList::default();
    let mut line = String::new();
    let mut answer_line = || {
        line.clear();
        if io::stdin().read_line(&mut line)? == 0 {
            return Ok(false);
        }
        let answer = loads(&line).and_then(|command| answer_command(&mut project, &mut list, command.as_list()?));
        print(&(answer.ok_or_else(|| io::Error::other("a line is no command"))? + "\n")).map(|()| true)
    };
    Some(loop {
        match answer_line() {
            Ok(true) => {}
            end => break end.map(|_| ()),
        }
    })
}

fn answer_command(project: &mut Project, list: &mut WaitingList, command: &[Value]) -> Option<String> {
    let (name, args) = command.split_first()?;
    let name = name.as_str()?;
    if name == "drop" {
        *list = WaitingList::default();
        return Some("null".to_string());
    }
    if name == "sync" || list.version() == 0 {
        list.catch_up(project, false);
    }
    let version = list.version();
    match (name, args) {
        ("sync", []) => {}
        ("changed", names) => {
            list.take_changes(project, names.iter().filter_map(Value::as_str));
        }
        ("page", [offset, own]) => {
            let items = format_pairs(&list.list(own.as_str(), offset.as_position()?));
            return Some(format!("{{\"version\":{version},\"count\":{},\"items\":{items}}}", list.count(own.as_str())));
        }
        ("news", [seen, own]) => {
            let news = list.format_news(seen.as_position()? as u64, own.as_str());
            return Some(news.unwrap_or_else(|| "null".to_string()));
        }
        _ => return None,
    }
    Some(format!("{{\"version\":{}}}", list.version()))
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::time::{Duration, SystemTime};

    use super::*;
    use crate::waiting::tests::{ID, PAGE, make_vault, write};

    #[test]
    fn a_watched_folder_is_listed_again_only_when_something_differs() {
        let vault = make_vault("watched");
        let request = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html", "revisable": true}}"#);
        write(&vault, "specs/a.html", PAGE);
        write(&vault, &format!("tmp/review/{ID}.request.json"), &request);
        let answer = format!(r#"{{"id": "{ID}", "verdict": "approved", "at": "2026-12-24T10:00:00Z"}}"#);
        write(&vault, &format!("tmp/review/{ID}.verdict.json"), &answer);
        write(&vault, &format!("tmp/review/{ID}.verdict.taken"), "");
        let noon = crate::pytext::parse_iso("2026-12-24T12:00:00Z").unwrap();
        let mut project = Project::open(&vault).at(noon);
        let mut list = WaitingList::default();
        assert!(list.catch_up(&mut project, true));
        assert_eq!((list.count(None), list.count(Some(ID))), (1, 0));
        assert!(list.folder.is_none(), "a folder changed a moment ago is listed again");

        // The time of an open folder that changed long ago.
        let old = SystemTime::now() - Duration::from_secs(60);
        list.folder = Some(Meta::look(project.review_folder()));
        let page = fs::OpenOptions::new().write(true).open(vault.join("specs/a.html")).unwrap();
        assert!(!list.catch_up(&mut project, true) && list.folder.is_some());
        page.set_modified(old).unwrap();
        drop(page);
        assert!(!list.catch_up(&mut project, true) && list.folder.is_none(), "a page has another time");

        list.folder = Some(Meta::look(project.review_folder()));
        let mut project = project.at(noon + 86_400.0);
        assert!(list.catch_up(&mut project, true), "the review ended by age");
        assert_eq!(list.count(None), 0);
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_file_written_again_with_the_same_time_and_size_is_read_when_it_is_named() {
        let vault = make_vault("same");
        let name = format!("{ID}.request.json");
        let path = vault.join("tmp/review").join(&name);
        let time = SystemTime::now() - Duration::from_secs(60);
        let put = |title: &str| {
            fs::write(&path, format!(r#"{{"id": "{ID}", "surface": "web", "file": "a.md", "title": "{title}"}}"#))
                .unwrap();
            fs::OpenOptions::new().write(true).open(&path).unwrap().set_modified(time).unwrap();
        };
        put("One");
        let (mut project, mut list) = (Project::open(&vault), WaitingList::default());
        list.catch_up(&mut project, true);
        let seen = list.version();
        put("Two");
        assert!(!list.take_changes(&mut project, ["x.lock", "y.tmp", "serve.json", "log"].into_iter()));
        assert!(list.take_changes(&mut project, [name.as_str()].into_iter()));
        assert_eq!((list.list(None, 0)[0].title.as_str(), list.version()), ("Two", seen + 1));
        assert!(!list.take_changes(&mut project, [""].into_iter()));
        let news = format!(r#"{{"seen":{},"reset":false,"count":1,"add":[["{ID}","Two"]],"remove":[]}}"#, seen + 1);
        assert_eq!(list.format_news(seen, None), Some(news));
        fs::remove_file(&path).unwrap();
        assert!(list.take_changes(&mut project, [""].into_iter()) && list.count(None) == 0);
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    /// Twelve answered pages of one folder with an open question each. A list that
    /// is kept is held against one that is built anew.
    #[test]
    fn a_kept_list_follows_every_page_and_the_reviews_of_a_shared_document() {
        let vault = make_vault("kept");
        let file = |name: &str| vault.join("tmp/review").join(name);
        let name = |at: usize| format!("20261110T0900{at:02}-abc001");
        let ask = |at: usize, page: usize| {
            let body = format!(
                r#"{{"id": "{}", "surface": "web", "file": "specs/p{page}.html", "revisable": true}}"#,
                name(at)
            );
            fs::write(file(&format!("{}.request.json", name(at))), body).unwrap();
        };
        for at in 0..12 {
            write(&vault, &format!("specs/p{at}.html"), PAGE);
            ask(at, at);
            let answer = format!(r#"{{"id": "{}", "verdict": "approved", "at": "2026-12-24T10:00:00Z"}}"#, name(at));
            fs::write(file(&format!("{}.verdict.json", name(at))), answer).unwrap();
            fs::write(file(&format!("{}.verdict.taken", name(at))), "").unwrap();
        }
        let noon = crate::pytext::parse_iso("2026-12-24T12:00:00Z").unwrap();
        let (mut project, mut list) = (Project::open(&vault).at(noon), WaitingList::default());
        let mut follow = |names: &[&str], count: usize| {
            // The time of a folder that changed long ago.
            list.folder = Some(Meta::look(project.review_folder()));
            if names.is_empty() {
                list.catch_up(&mut project, true);
            } else {
                list.take_changes(&mut project, names.iter().copied());
            }
            let mut anew = WaitingList::default();
            anew.catch_up(&mut Project::open(&vault).at(noon), false);
            assert_eq!(format_pairs(&list.list(None, 0)), format_pairs(&anew.list(None, 0)), "{names:?}");
            assert_eq!(list.count(None), count, "{names:?}");
        };
        follow(&[""], 12);
        write(&vault, "specs/p3.html", "<p>no question is left here</p>");
        follow(&[], 11);
        fs::remove_file(vault.join("specs/p4.html")).unwrap();
        follow(&[], 10);
        write(&vault, "specs/p4.html", PAGE);
        write(&vault, "specs/p3.html", PAGE);
        follow(&[], 12);

        // A later request takes a page over, lists another in its place, and goes.
        let later = format!("{}.request.json", name(40));
        ask(40, 5);
        follow(&[&later], 12);
        fs::write(file(&format!("{}.closed", name(5))), "").unwrap();
        follow(&[&format!("{}.closed", name(5))], 12);
        ask(40, 10);
        follow(&[&later], 11);
        fs::remove_file(file(&later)).unwrap();
        follow(&[&later], 11);
        fs::remove_file(file(&format!("{}.closed", name(5)))).unwrap();
        follow(&[""], 12);
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }

    /// Another process that keeps a request from being read hides its change only
    /// until it lets go.
    #[cfg(windows)]
    #[test]
    fn a_request_that_could_not_be_read_is_read_at_the_next_look() {
        use std::os::windows::fs::OpenOptionsExt;

        let vault = make_vault("kept-held");
        let name = format!("{ID}.request.json");
        let path = vault.join("tmp/review").join(&name);
        let put = |title: &str| {
            fs::write(&path, format!(r#"{{"id": "{ID}", "surface": "web", "file": "a.md", "title": "{title}"}}"#))
                .unwrap();
        };
        put("Seeds");
        let (mut project, mut list) = (Project::open(&vault), WaitingList::default());
        list.catch_up(&mut project, true);
        put("Seeds, all of them");
        let held = fs::OpenOptions::new().read(true).share_mode(0).open(&path).unwrap();
        list.take_changes(&mut project, [name.as_str()].into_iter());
        assert_eq!(list.list(None, 0)[0].title, "Seeds");
        drop(held);
        assert!(list.catch_up(&mut project, true));
        assert_eq!(list.list(None, 0)[0].title, "Seeds, all of them");

        // The notes of an answered page hold its answer, and are held in their turn.
        write(&vault, "specs/a.html", PAGE);
        let text = format!(r#"{{"id": "{ID}", "surface": "web", "file": "specs/a.html", "revisable": true}}"#);
        write(&vault, &format!("tmp/review/{ID}.request.json"), &text);
        write(&vault, &format!("tmp/review/{ID}.verdict.json"), &format!(r#"{{"id": "{ID}", "verdict": "approved"}}"#));
        write(&vault, &format!("tmp/review/{ID}.verdict.taken"), "");
        let notes = format!("{ID}.notes.0.json");
        write(&vault, &format!("tmp/review/{notes}"), r#"{"answers": {"q1": {"choice": "yes"}}}"#);
        list.catch_up(&mut project, false);
        assert_eq!(list.count(None), 0);
        let held = fs::OpenOptions::new().read(true).share_mode(0).open(vault.join("tmp/review").join(&notes)).unwrap();
        assert!(!list.take_changes(&mut project, [notes.as_str()].into_iter()) && list.count(None) == 0);
        drop(held);
        write(&vault, &format!("tmp/review/{notes}"), "{}");
        assert!(list.catch_up(&mut project, true) && list.count(None) == 1);

        // A later request of another document is held while the question is answered.
        let later = "tmp/review/20261110T090100-abc002.request.json";
        write(&vault, later, r#"{"id": "20261110T090100-abc002", "surface": "web", "file": "specs/b.md"}"#);
        let held = fs::OpenOptions::new().read(true).share_mode(0).open(vault.join(later)).unwrap();
        write(&vault, &format!("tmp/review/{notes}"), r#"{"answers": {"q1": {"choice": "yes"}}}"#);
        assert!(list.catch_up(&mut project, true) && list.count(None) == 0);
        drop(held);
        assert!(list.catch_up(&mut project, true) && list.count(None) == 1);
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
