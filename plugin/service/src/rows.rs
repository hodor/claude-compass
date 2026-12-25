//! What the main page lists of the reviews of one vault: those that wait on the
//! human, the newest answered of those that are over, and how many others are
//! open. A page to read is not among them.
//!
//! Each review is held as it was last judged, without the content of its files. A
//! reading opens the files of a review that changed, or that time or a changed
//! request can have ended, and the newer requests that it is held against.
//!
//! A folder link that changes which of the documents shown in Obsidian are the
//! same one has a review judged again only once a request, or one of the review's
//! own files, changes too.

use std::cmp::Ordering;
use std::collections::HashMap;
use std::mem;
use std::sync::Arc;

use crate::order;
use crate::pyvalue::{Value, codes};
use crate::waiting::{
    Files, Listed, Meta, Project, Reader, Seen, Standing, beside, hash_of, now_seconds, read_title, stem_of,
};

/// How much later than its file's time the time an answer names can be, as
/// where two clocks differ.
const CLOCK_SLACK: f64 = 60.0;
/// The age in seconds up to which each look asks for the time of an answer file.
const RECENT: f64 = 60.0;

/// One review as the page lists it.
pub struct Row {
    pub id: String,
    /// Its title, or the name of its first document.
    pub title: String,
    /// When its request was written, or for a review that is over when it was
    /// last answered, in seconds since the epoch.
    pub at: f64,
}

/// The order of rows, the newest first.
pub fn newest_first(a: &Row, b: &Row) -> Ordering {
    let ids = || codes(&b.id).cmp(codes(&a.id));
    b.at.total_cmp(&a.at).then_with(ids).then_with(|| codes(&b.title).cmp(codes(&a.title)))
}

/// What the page lists of one vault.
#[derive(Default)]
pub struct Rows {
    /// Newest request first.
    pub waiting: Vec<Arc<Row>>,
    /// Newest answer first.
    pub ended: Vec<Arc<Row>>,
    /// How many reviews have every document answered, are not over and do not
    /// wait.
    pub answered: usize,
}

/// How a review stands. A newer request only moves one towards the last.
#[derive(Clone, Copy, PartialEq, PartialOrd)]
enum Stand {
    /// A request that is still being written, or no review to answer.
    Nothing,
    Waits,
    Answered,
    Over,
}

/// One review as it was last judged.
struct Held {
    /// Stands for the name of its request file.
    key: u64,
    /// Stands for the names, times and sizes of its files, 0 for a review that is
    /// to be judged again at the next look.
    print: u64,
    stand: Stand,
    /// None where the page has nothing to list of it.
    row: Option<Arc<Row>>,
    /// Whether the answers of a review that is over were read for its row.
    is_read: bool,
    /// When time alone changes how it stands, in seconds since the epoch.
    ends: f64,
    /// Whether another request can change how it stands.
    hangs: bool,
    /// The files in the review folder that can change it with no name added there
    /// or taken away.
    files: Files,
    /// The pages with its questions.
    pages: Files,
}

impl Held {
    /// The review of the request file `name`, which `last` holds as it was judged
    /// before. One that hangs on a file that cannot be read now, and was not read
    /// before, stands as it did.
    fn judge(reader: &mut Reader, name: &str, (key, print): (u64, u64), last: Option<Self>) -> Self {
        let mut review = Self {
            key,
            print,
            stand: Stand::Over,
            row: None,
            is_read: false,
            ends: f64::INFINITY,
            hangs: false,
            files: Files::new(),
            pages: Files::new(),
        };
        reader.begin();
        if !reader.listing.lists_or_has(&beside(name, ".closed")) {
            let request = reader.request(name).filter(|request| !request.read_only);
            let id = request.as_ref().and_then(|request| request.id.as_ref()?.as_str());
            if let (Some(request), Some(id)) = (&request, id) {
                let waits = reader.is_waiting(name, request);
                if waits || matches!(reader.standing(name, stem_of(name)), Standing::Open(_)) {
                    review.stand = if waits { Stand::Waits } else { Stand::Answered };
                    let sent = reader.listing.get(name).map_or(0.0, Meta::seconds);
                    review.row =
                        waits.then(|| Arc::new(Row { id: id.into(), title: read_title(request, id), at: sent }));
                    review.ends = reader.find_end(name, request).unwrap_or(f64::INFINITY);
                    review.hangs = reader.asks_later;
                } else {
                    // One that age ended stays over.
                    review.hangs = reader.asks_later && !reader.age(name, request).1;
                }
            } else {
                review.stand = Stand::Nothing;
            }
        }
        let opened = reader.finish();
        if review.stand != Stand::Over {
            review.watch(opened, reader);
        }
        review.note_unread(reader);
        let Some(last) = last.filter(|last| last.stand != Stand::Nothing) else {
            return review;
        };
        let lacks_later = reader.asks_later && reader.is_later_unknown;
        let mut is_unknown = reader.is_unknown || lacks_later && last.stand > review.stand;
        if !is_unknown && review.stand == Stand::Over {
            if last.stand == Stand::Over {
                review.row = last.row;
                return review;
            }
            review.read_row(reader, name, false);
            is_unknown = reader.is_unknown;
        }
        if is_unknown { Self { print: 0, files: review.files, pages: review.pages, ..last } } else { review }
    }

    /// Has the review judged again at the next look where a file it was judged by
    /// could not be read, or is so new that a later change may not show.
    fn note_unread(&mut self, reader: &Reader) {
        let is_unread = !reader.is_whole || reader.is_unknown || reader.asks_later && reader.is_later_unread;
        if is_unread || reader.is_recent {
            self.print = 0;
        }
    }

    fn watch(&mut self, opened: Files, reader: &Reader) {
        (self.files, self.pages) = opened.into_iter().partition(|file| file.path.parent() == Some(reader.review));
        self.files.shrink_to_fit();
    }

    /// Reads the answers of a review that is over for its row, which stays as it
    /// was where one of them cannot be read now. With `is_shown`, or while an
    /// answer is still being written, their files are looked at from here on.
    fn read_row(&mut self, reader: &mut Reader, name: &str, is_shown: bool) {
        reader.begin();
        let request = reader.request(name).filter(|request| !request.read_only);
        let row = request.and_then(|request| {
            let id = request.id.as_ref().and_then(Value::as_str)?;
            let answers = reader.read_answers(name, &request);
            let at = reader.find_last_written(&answers.files)?;
            Some(Arc::new(Row { id: id.into(), title: read_title(&request, id), at }))
        });
        let opened = reader.finish();
        self.note_unread(reader);
        if reader.is_unknown {
            return;
        }
        if is_shown || row.is_none() {
            self.watch(opened, reader);
        }
        self.is_read = true;
        self.row = row;
    }
}

/// The reviews of one vault as they were last read.
#[derive(Default)]
pub struct RowList {
    /// In the order of the listing.
    held: Vec<Held>,
    /// Stands for the request files, 0 when one of them is so new that a later
    /// change may not show.
    requests: u64,
    /// The newer requests that an answered review was held against.
    listed: HashMap<u64, Listed>,
    /// The review folder as it was before it was listed, None when it is to be
    /// listed again.
    folder: Option<Seen>,
    /// When time alone changes the rows, in seconds since the epoch.
    until: f64,
    pub rows: Arc<Rows>,
}

impl RowList {
    /// Has the next look read them again.
    pub fn expire(&mut self) {
        self.folder = None;
    }

    /// Whether nothing changed since they were read. A file in the review folder
    /// that has not changed for `RECENT` is looked at with `is_thorough` alone.
    pub fn is_current(&self, is_thorough: bool) -> bool {
        let now = now_seconds();
        let is_old = |file: &Seen| file.settled && file.meta.is_some_and(|meta| meta.seconds() < now - RECENT);
        let is_same = |review: &Held| {
            review.pages.iter().all(Seen::is_same)
                && review.files.iter().all(|file| !is_thorough && is_old(file) || file.is_same())
        };
        self.folder.as_ref().is_some_and(Seen::is_same) && now < self.until && self.held.iter().all(is_same)
    }

    /// The rows of the `most` newest of the reviews that are over, those answered in
    /// the last `window` seconds. `found` holds the request file of each review.
    #[inline(never)]
    fn read_ended(
        &mut self,
        reader: &mut Reader,
        found: &[(&str, Meta, u64)],
        window: f64,
        most: usize,
    ) -> Vec<Arc<Row>> {
        let now = reader.now;
        let mut over: Vec<(f64, usize)> = Vec::new();
        for (at, _) in self.held.iter().enumerate().filter(|(_, review)| review.stand == Stand::Over) {
            let written = reader.last_answer_file(found[at].0).filter(|written| written + CLOCK_SLACK >= now - window);
            over.extend(written.map(|written| (written, at)));
        }
        order::sort_by(&mut over, |a, b| b.0.total_cmp(&a.0));
        let mut ended: Vec<(Arc<Row>, usize)> = Vec::new();
        for (written, at) in over {
            if ended.len() >= most && ended.last().is_some_and(|(last, _)| last.at > written + CLOCK_SLACK) {
                break;
            }
            let review = &mut self.held[at];
            if !review.is_read {
                review.read_row(reader, found[at].0, false);
            }
            if let Some(row) = review.row.as_ref().filter(|row| now - row.at <= window) {
                let place = ended.partition_point(|(held, _)| newest_first(held, row).is_lt());
                ended.insert(place, (Arc::clone(row), at));
                ended.truncate(most);
            }
        }
        for (row, at) in &mut ended {
            let review = &mut self.held[*at];
            if review.files.is_empty() {
                review.read_row(reader, found[*at].0, true);
                if let Some(read) = &review.row {
                    row.clone_from(read);
                }
            }
        }
        ended.into_iter().map(|(row, _)| row).collect()
    }

    /// Reads what changed. Of the reviews that are over, the `most` newest with an
    /// answer at most `window` seconds old are listed. An answer is not written
    /// before the time it names, so the times of the answer files, which the
    /// listing gives, say which of these reviews have to be opened. A folder that
    /// cannot be listed now leaves the rows as they are.
    pub fn read(&mut self, project: &mut Project, window: f64, most: usize) {
        self.folder = None;
        // Looked at first, so that a change during the reading shows.
        let folder = Seen::look(project.review_folder().to_path_buf());
        let Ok(listing) = project.list_folder() else {
            return;
        };
        let mut reader = project.read(&listing);
        let now = reader.now;
        let found = listing.list_requests();
        let is_settled = found.iter().all(|(_, meta, _)| meta.is_settled());
        let names = found.iter().map(|(name, meta, _)| (name, meta)).collect::<Vec<_>>();
        // Where the documents of some requests are hangs on Obsidian's folder.
        let requests = if is_settled { hash_of((names, reader.obsidian_root())) } else { 0 };
        let mut are_same = mem::replace(&mut self.requests, requests) == requests && is_settled;
        let mut former: HashMap<u64, Held> =
            mem::take(&mut self.held).into_iter().map(|held| (held.key, held)).collect();
        let mut lasts: Vec<(Option<Held>, bool)> = Vec::with_capacity(found.len());
        for &(name, _, print) in &found {
            let last = former.remove(&hash_of(name));
            let is_same = last.as_ref().is_some_and(|last| {
                last.print == print && now < last.ends && last.files.iter().chain(&last.pages).all(Seen::is_same)
            });
            // The listing can be older than the request, the first file that was looked at.
            let request = last.as_ref().filter(|_| !is_same).and_then(|last| last.files.first());
            if request.is_some_and(|request| !request.is_unchanged()) {
                are_same = false;
                self.listed.remove(&hash_of(name));
            }
            lasts.push((last, is_same));
        }
        if self.listed.len() > found.len() {
            self.listed.clear();
        }
        reader.listed = Some(mem::take(&mut self.listed));
        self.held.reserve_exact(found.len());
        for (&(name, _, print), (last, is_same)) in found.iter().zip(lasts) {
            let review = match last {
                Some(last) if is_same && (are_same || !last.hangs) => last,
                last => Held::judge(&mut reader, name, (hash_of(name), print), last),
            };
            self.held.push(review);
        }

        self.listed = reader.listed.take().unwrap_or_default();
        let ended = self.read_ended(&mut reader, &found, window, most);
        let of = |stand: Stand| self.held.iter().filter(move |review| review.stand == stand);
        let mut waiting: Vec<Arc<Row>> = of(Stand::Waits).filter_map(|review| review.row.clone()).collect();
        order::sort_by(&mut waiting, |a, b| newest_first(a, b));
        let ends = self.held.iter().map(|review| review.ends).chain(ended.iter().map(|row| row.at + window));
        self.until = ends.fold(f64::INFINITY, f64::min);
        self.rows = Arc::new(Rows { waiting, ended, answered: of(Stand::Answered).count() });
        self.folder = self.held.iter().all(|review| review.print != 0).then_some(folder);
    }
}

#[cfg(all(test, windows))]
mod tests {
    use std::fs;
    use std::os::windows::fs::OpenOptionsExt;

    use super::*;
    use crate::waiting::tests::{PAGE, make_vault, write};

    /// While another program holds a file that a review hangs on, the review
    /// stands as it did.
    #[test]
    fn a_review_that_hangs_on_a_held_file_stands_as_it_did() {
        let vault = make_vault("rows");
        let hold = |name: &str| fs::OpenOptions::new().read(true).share_mode(0).open(vault.join(name)).unwrap();
        let ask = |id: &str, files: &str| {
            let text = format!(r#"{{"id": "{id}", "surface": "web", "revisable": true, "files": [{files}]}}"#);
            write(&vault, &format!("tmp/review/{id}.request.json"), &text);
        };
        let (first, newer) = ("20261110T090000-abc001", "20261110T090100-abc002");
        let mut list = RowList::default();
        let mut read = || {
            list.read(&mut Project::open(&vault), 1e6, 10);
            (list.rows.waiting.len(), list.rows.answered, list.rows.ended.len())
        };
        write(&vault, "specs/b.html", PAGE);
        ask(first, r#"{"file": "specs/a.md"}, {"file": "specs/b.html"}"#);
        ask(newer, r#"{"file": "specs/b.html"}"#);
        let verdict = format!(r#"{{"id": "{first}", "verdict": "approved"}}"#);
        write(&vault, &format!("tmp/review/{first}.verdict.json"), &verdict);
        assert_eq!(read(), (1, 1, 0), "the newer review holds the question");
        let held = hold(&format!("tmp/review/{newer}.request.json"));
        write(&vault, &format!("tmp/review/{first}.verdict.taken"), "");
        assert_eq!(read(), (1, 1, 0), "the newer request is held");
        drop(held);

        let answer = format!("tmp/review/{newer}.verdict.json");
        write(&vault, &answer, &format!(r#"{{"id": "{newer}", "verdict": "approved"}}"#));
        write(&vault, &format!("tmp/review/{newer}.closed"), "");
        let held = hold(&answer);
        assert_eq!(read(), (1, 1, 0), "the answer is held");
        drop(held);
        assert_eq!(read(), (0, 1, 1));
        fs::remove_dir_all(vault.parent().unwrap()).unwrap();
    }
}
