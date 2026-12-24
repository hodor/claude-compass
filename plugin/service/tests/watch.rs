//! The folder watch of the review service, driven through the binary as a process. Every system runs the same cases.
//!
//! The command these tests need, over the same folder watch the server holds folders with:
//! `compass-review-service selftest follow <folder>...` holds each folder, numbered from 0 in argument order, and
//! writes one UTF-8 line per event on stdout, flushed at once:
//!
//! - `ready`: every argument is held, and each folder that exists is watched.
//! - `changed <n> <name>`: a file of folder `n` changed; `<name>` is the rest of the line.
//! - `lost <n>`: the watch of folder `n` is over.
//! - `watched <n>`: folder `n` is watched, after a loss or after it was not there.
//! - `released <n>`: the answer to the stdin line `release <n>`, which gives up that hold.
//!
//! It exits 0 when stdin ends.
//!
//! The binary under test is `COMPASS_SERVICE_UNDER_TEST`, else the one cargo built, else the one in the folder above
//! this test binary's own, where cargo leaves it: a test binary built on one system then runs on another.
//!
//! Adversarial themes: a rename that reports one of its two names, a folder reached through a link whose events carry
//! another path, a recursive system watch that reports files of subfolders, a folder that comes back unwatched, and a
//! released watch that keeps its handle.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{Receiver, channel};
use std::thread;
use std::time::{Duration, Instant};

/// The longest a change takes to be reported.
const SEEN: Duration = Duration::from_millis(200);
/// The longest a folder that is made again stays unwatched.
const AGAIN: Duration = Duration::from_secs(2);
/// How long silence is listened to.
const QUIET: Duration = Duration::from_millis(600);
/// The longest the process takes to start or to end.
const START: Duration = Duration::from_secs(10);

fn service() -> PathBuf {
    if let Some(named) = std::env::var_os("COMPASS_SERVICE_UNDER_TEST") {
        return named.into();
    }
    let built = PathBuf::from(env!("CARGO_BIN_EXE_compass-review-service"));
    if built.is_file() {
        return built;
    }
    let own = std::env::current_exe().unwrap();
    let above = own.parent().and_then(Path::parent).unwrap();
    above.join(format!("compass-review-service{}", std::env::consts::EXE_SUFFIX))
}

/// A new empty folder under the system's temp folder, removed when dropped.
struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Self {
        static MADE: AtomicUsize = AtomicUsize::new(0);
        let number = MADE.fetch_add(1, Ordering::Relaxed);
        let root = std::env::temp_dir().join(format!("crs-follow-{}-{number}", std::process::id()));
        fs::create_dir_all(&root).unwrap();
        Self(root)
    }

    fn folder(&self, name: &str) -> PathBuf {
        let folder = self.0.join(name);
        fs::create_dir_all(&folder).unwrap();
        folder
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        // `remove_dir_all` removes a link and leaves what it points at.
        let _ = fs::remove_dir_all(&self.0);
    }
}

/// A link to the folder `target`, which may be absent: a symbolic link, or on Windows without the right to make one,
/// a junction.
fn link(target: &Path, link: &Path) {
    #[cfg(unix)]
    std::os::unix::fs::symlink(target, link).unwrap();
    #[cfg(windows)]
    if std::os::windows::fs::symlink_dir(target, link).is_err() {
        let made = Command::new("cmd").args(["/c", "mklink", "/J"]).arg(link).arg(target).output().unwrap();
        assert!(made.status.success(), "no link to {}: {made:?}", target.display());
    }
}

/// One `selftest follow` process and the lines it wrote.
struct Follow {
    child: Child,
    stdin: Option<ChildStdin>,
    lines: Receiver<String>,
    seen: Vec<String>,
}

impl Follow {
    fn start(folders: &[&Path]) -> Result<Self, String> {
        let mut child = Command::new(service())
            .args(["selftest", "follow"])
            .args(folders)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|error| format!("{}: {error}", service().display()))?;
        let stdin = child.stdin.take();
        let out = BufReader::new(child.stdout.take().unwrap());
        let err = BufReader::new(child.stderr.take().unwrap());
        let (queue, lines) = channel();
        let told = queue.clone();
        thread::spawn(move || out.lines().map_while(Result::ok).try_for_each(|line| queue.send(line)));
        thread::spawn(move || {
            err.lines().map_while(Result::ok).try_for_each(|line| told.send(format!("stderr: {line}")))
        });
        let mut follow = Self { child, stdin, lines, seen: Vec::new() };
        follow.wait(Instant::now(), START, &["ready".to_string()])?;
        Ok(follow)
    }

    /// Waits until each line of `wanted` has arrived, at most `within` after `since`.
    fn wait(&mut self, since: Instant, within: Duration, wanted: &[String]) -> Result<(), String> {
        let end = since + within;
        let mut left: Vec<&String> = wanted.iter().collect();
        let mut got = Vec::new();
        while !left.is_empty() {
            let Ok(line) = self.lines.recv_timeout(end.saturating_duration_since(Instant::now())) else {
                return Err(format!("no {left:?} within {within:?}; got {got:?}; before it {:?}", self.seen));
            };
            left.retain(|wanted| **wanted != line);
            got.push(line.clone());
            self.seen.push(line);
        }
        Ok(())
    }

    /// The lines that arrive within `time`.
    fn listen(&mut self, time: Duration) -> Vec<String> {
        let end = Instant::now() + time;
        let mut got = Vec::new();
        while let Ok(line) = self.lines.recv_timeout(end.saturating_duration_since(Instant::now())) {
            got.push(line);
        }
        self.seen.extend(got.iter().cloned());
        got
    }

    fn count(&self, line: &str) -> usize {
        self.seen.iter().filter(|seen| *seen == line).count()
    }

    fn release(&mut self, number: usize) -> Result<(), String> {
        let stdin = self.stdin.as_mut().unwrap();
        writeln!(stdin, "release {number}").and_then(|()| stdin.flush()).map_err(|error| error.to_string())?;
        self.wait(Instant::now(), AGAIN, &[format!("released {number}")])
    }

    /// Ends stdin, and tells how the process ended.
    fn end(mut self) -> Result<(), String> {
        self.stdin = None;
        let end = Instant::now() + START;
        while Instant::now() < end {
            if let Some(status) = self.child.try_wait().map_err(|error| error.to_string())? {
                return if status.success() { Ok(()) } else { Err(format!("exit {status}; {:?}", self.seen)) };
            }
            thread::sleep(Duration::from_millis(10));
        }
        Err("still running after stdin ended".to_string())
    }
}

impl Drop for Follow {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn changed(number: usize, name: &str) -> String {
    format!("changed {number} {name}")
}

/// Fails with every row of `rows` that did not hold.
fn check(rows: Vec<(&str, Result<(), String>)>) {
    let failed: Vec<String> =
        rows.into_iter().filter_map(|(name, row)| row.err().map(|why| format!("{name}: {why}"))).collect();
    assert!(failed.is_empty(), "{}", failed.join("\n"));
}

/// Writes `name` in `folder` and waits for folder `number` to report it.
fn write_is_seen(follow: &mut Follow, number: usize, folder: &Path, name: &str) -> Result<(), String> {
    let since = Instant::now();
    fs::write(folder.join(name), "x").map_err(|error| format!("write {name}: {error}"))?;
    follow.wait(since, SEEN, &[changed(number, name)])
}

type Step = fn(&Path, &Path);

/// Adversarial where: one kind of change raises no report or a late one, a rename or a move tells one of its two
/// sides only, so a page keeps showing a file that is gone, or a name with a space or a letter outside ASCII arrives
/// cut or re-encoded.
#[test]
fn each_change_reports_its_name_within_200_ms() {
    // Each step is given the watched folder and a folder outside it.
    let rows: [(&str, Step, Step, &[&str]); 6] = [
        ("made", |_, _| {}, |f, _| drop(fs::File::create(f.join("made.json")).unwrap()), &["made.json"]),
        (
            "written",
            |f, _| fs::write(f.join("held.json"), "x").unwrap(),
            |f, _| {
                let mut file = fs::OpenOptions::new().append(true).open(f.join("held.json")).unwrap();
                file.write_all(b"more").unwrap();
            },
            &["held.json"],
        ),
        (
            "renamed",
            |f, _| fs::write(f.join("old name.json"), "x").unwrap(),
            |f, _| fs::rename(f.join("old name.json"), f.join("verão jardim.json")).unwrap(),
            &["old name.json", "verão jardim.json"],
        ),
        (
            "written whole outside and moved in",
            |_, out| fs::write(out.join("whole.json"), "x").unwrap(),
            |f, out| fs::rename(out.join("whole.json"), f.join("whole.json")).unwrap(),
            &["whole.json"],
        ),
        (
            "moved out",
            |f, _| fs::write(f.join("leaving.json"), "x").unwrap(),
            |f, out| fs::rename(f.join("leaving.json"), out.join("leaving.json")).unwrap(),
            &["leaving.json"],
        ),
        (
            "removed",
            |f, _| fs::write(f.join("gone.json"), "x").unwrap(),
            |f, _| fs::remove_file(f.join("gone.json")).unwrap(),
            &["gone.json"],
        ),
    ];
    let run = |prepare: Step, act: Step, names: &[&str]| {
        let scratch = Scratch::new();
        let (folder, outside) = (scratch.folder("reviews"), scratch.folder("outside"));
        prepare(&folder, &outside);
        let mut follow = Follow::start(&[&folder])?;
        let since = Instant::now();
        act(&folder, &outside);
        follow.wait(since, SEEN, &names.iter().map(|name| changed(0, name)).collect::<Vec<_>>())?;
        follow.end()
    };
    check(rows.iter().map(|(name, prepare, act, names)| (*name, run(*prepare, *act, names))).collect());
}

/// Adversarial where: the watch is kept under the path it was given while the system reports the resolved one, so no
/// event of a linked folder finds it, or a folder that is not there cannot be resolved and is never matched once made.
#[test]
fn a_folder_reached_through_a_link_reports_by_its_own_name() {
    let run = |linked_parent: bool, absent: bool| {
        let scratch = Scratch::new();
        let real = scratch.folder("real");
        let via = scratch.0.join("via");
        link(&real, &via);
        let (real, held) = if linked_parent { (real.join("inner"), via.join("inner")) } else { (real, via) };
        if !absent {
            fs::create_dir_all(&real).unwrap();
        }
        let mut follow = Follow::start(&[&held])?;
        if absent {
            let since = Instant::now();
            fs::create_dir_all(&real).unwrap();
            follow.wait(since, AGAIN, &["watched 0".to_string()])?;
        }
        write_is_seen(&mut follow, 0, &held, "through the link.json")?;
        write_is_seen(&mut follow, 0, &real, "behind the link.json")?;
        follow.end()
    };
    check(vec![
        ("the folder is a link", run(false, false)),
        ("a parent is a link", run(true, false)),
        ("a parent is a link, the folder made later", run(true, true)),
    ]);
}

/// Adversarial where: two held paths that resolve to one folder share one entry, so the second takes the events of
/// the first, or releasing one ends the system watch that the other still needs.
#[test]
fn one_folder_held_by_two_paths_keeps_reporting_after_one_is_released() {
    let run = |released: usize| {
        let scratch = Scratch::new();
        let real = scratch.folder("real");
        let via = scratch.0.join("via");
        link(&real, &via);
        let mut follow = Follow::start(&[&via, &real])?;
        let since = Instant::now();
        fs::write(real.join("both.json"), "x").unwrap();
        follow.wait(since, SEEN, &[changed(0, "both.json"), changed(1, "both.json")])?;
        follow.release(released)?;
        follow.listen(QUIET);
        write_is_seen(&mut follow, 1 - released, &real, "after.json")?;
        follow.listen(QUIET);
        if follow.count(&changed(released, "after.json")) > 0 {
            return Err(format!("the released folder still reports: {:?}", follow.seen));
        }
        follow.end()
    };
    check(vec![("the link released", run(0)), ("the real path released", run(1))]);
}

/// Adversarial where: only the first folder held is watched, a change is reported under the wrong folder, or a page
/// folder inside the review folder loses its events to the folder around it.
#[test]
fn a_page_folder_watched_beside_the_review_folder_reports_too() {
    let run = || {
        let scratch = Scratch::new();
        let review = scratch.folder("reviews");
        let folders = [review.clone(), scratch.folder("specs"), scratch.folder("reviews/pages"), scratch.folder("s")];
        let names = ["request.json", "beside.html", "inside.html", "short.html"];
        let held: Vec<&Path> = folders.iter().map(PathBuf::as_path).collect();
        let mut follow = Follow::start(&held)?;
        for (number, folder) in folders.iter().enumerate() {
            write_is_seen(&mut follow, number, folder, names[number])?;
        }
        follow.listen(QUIET);
        for number in 0..folders.len() {
            for (owner, name) in names.iter().enumerate().filter(|(owner, _)| *owner != number) {
                if follow.count(&changed(number, name)) > 0 {
                    return Err(format!("{name} of folder {owner} reported under {number}: {:?}", follow.seen));
                }
            }
        }
        follow.end()
    };
    check(vec![("four folders", run())]);
}

/// Adversarial where: a system watch that covers the whole tree reports the files of subfolders as files of the
/// review folder.
#[test]
fn only_the_files_of_the_folder_itself_are_reported() {
    let run = |made_after: bool| {
        let scratch = Scratch::new();
        let review = scratch.folder("reviews");
        let deeper = review.join("drafts").join("older");
        if !made_after {
            fs::create_dir_all(&deeper).unwrap();
        }
        let mut follow = Follow::start(&[&review])?;
        fs::create_dir_all(&deeper).unwrap();
        fs::write(deeper.join("deep.json"), "x").unwrap();
        fs::write(review.join("drafts").join("near.json"), "x").unwrap();
        follow.listen(QUIET);
        write_is_seen(&mut follow, 0, &review, "top.json")?;
        let told: Vec<&String> =
            follow.seen.iter().filter(|line| line.contains("deep.json") || line.contains("near.json")).collect();
        if !told.is_empty() {
            return Err(format!("files of a subfolder reported: {told:?}"));
        }
        follow.end()
    };
    check(vec![("subfolders there at the start", run(false)), ("subfolders made under the watch", run(true))]);
}

/// Makes `folder` again, trying while the removed one is still held open by the system.
fn make_again(folder: &Path) -> Instant {
    let end = Instant::now() + AGAIN;
    loop {
        match fs::create_dir(folder) {
            Ok(()) => return Instant::now(),
            Err(error) if Instant::now() > end => panic!("{}: {error}", folder.display()),
            Err(_) => thread::sleep(Duration::from_millis(5)),
        }
    }
}

/// Adversarial where: the loss is not told or told twice, the folder that comes back stays unwatched, or it is
/// watched again in name only and reports nothing.
#[test]
fn a_removed_folder_is_lost_and_is_watched_again_within_2_s() {
    #[derive(Clone, Copy, PartialEq)]
    enum How {
        Empty,
        WithFiles,
        BackAtOnce,
        ThroughALink,
        AbsentAtTheStart,
    }
    let run = |how: How| {
        let scratch = Scratch::new();
        let folder = scratch.0.join("reviews");
        if how != How::AbsentAtTheStart {
            fs::create_dir(&folder).unwrap();
        }
        let held = if how == How::ThroughALink {
            let via = scratch.0.join("via");
            link(&folder, &via);
            via
        } else {
            folder.clone()
        };
        if how == How::WithFiles {
            fs::write(folder.join("one.json"), "x").unwrap();
            fs::write(folder.join("two.json"), "x").unwrap();
        }
        let mut follow = Follow::start(&[&held])?;
        let lost = "lost 0".to_string();
        if how != How::AbsentAtTheStart {
            let since = Instant::now();
            match how {
                How::WithFiles => fs::remove_dir_all(&folder).unwrap(),
                _ => fs::remove_dir(&folder).unwrap(),
            }
            if how != How::BackAtOnce {
                follow.wait(since, AGAIN, std::slice::from_ref(&lost))?;
            }
        }
        let since = make_again(&folder);
        let watched = "watched 0".to_string();
        if how == How::BackAtOnce {
            follow.wait(since, AGAIN, &[lost.clone(), watched])?;
        } else {
            follow.wait(since, AGAIN, &[watched])?;
        }
        write_is_seen(&mut follow, 0, &folder, "new.json")?;
        follow.listen(QUIET);
        let want = usize::from(how != How::AbsentAtTheStart);
        if follow.count(&lost) != want {
            return Err(format!("{} losses told, not {want}: {:?}", follow.count(&lost), follow.seen));
        }
        follow.end()
    };
    check(vec![
        ("an empty folder removed", run(How::Empty)),
        ("a folder removed with its files", run(How::WithFiles)),
        ("made again before the loss is told", run(How::BackAtOnce)),
        ("the target of a link removed", run(How::ThroughALink)),
        ("not there at the start", run(How::AbsentAtTheStart)),
    ]);
}

/// The inodes that the inotify instances of process `pid` watch.
#[cfg(target_os = "linux")]
fn watched_inodes(pid: u32) -> Vec<u64> {
    let entries = fs::read_dir(format!("/proc/{pid}/fdinfo")).unwrap();
    let texts = entries.filter_map(|entry| fs::read_to_string(entry.ok()?.path()).ok());
    texts
        .flat_map(|text| {
            let inodes = text.lines().filter(|line| line.starts_with("inotify ")).filter_map(|line| {
                let field = line.split(' ').find_map(|field| field.strip_prefix("ino:"))?;
                u64::from_str_radix(field, 16).ok()
            });
            inodes.collect::<Vec<_>>()
        })
        .collect()
}

/// Whether the system shows the process holding `folder`, or an error when it does not come to show `held` within
/// 2 s: on Linux by its inotify watches, on Windows by the parent of `folder`, which an open handle keeps from being
/// renamed. macOS shows neither.
fn holds_become(follow: &Follow, folder: &Path, held: bool) -> Result<(), String> {
    let end = Instant::now() + AGAIN;
    loop {
        #[cfg(target_os = "linux")]
        let holds = {
            use std::os::unix::fs::MetadataExt;
            watched_inodes(follow.child.id()).contains(&fs::metadata(folder).unwrap().ino())
        };
        #[cfg(windows)]
        let holds = {
            let parent = folder.parent().unwrap();
            let aside = parent.with_extension("aside");
            let _ = follow;
            match fs::rename(parent, &aside) {
                Ok(()) => {
                    fs::rename(&aside, parent).unwrap();
                    false
                }
                Err(_) => true,
            }
        };
        #[cfg(not(any(windows, target_os = "linux")))]
        let holds = {
            let _ = (follow, folder);
            held
        };
        if holds == held {
            return Ok(());
        }
        if Instant::now() > end {
            return Err(format!("{}: held is {holds}, not {held}", folder.display()));
        }
        thread::sleep(Duration::from_millis(20));
    }
}

/// Adversarial where: a released folder keeps reporting or keeps its handle, the release of one ends another's watch,
/// or a folder released while it is lost is watched again all the same.
#[test]
fn a_removed_watch_reports_nothing_and_holds_no_handle() {
    let release = || {
        let scratch = Scratch::new();
        let (first, second) = (scratch.folder("a/reviews"), scratch.folder("b/pages"));
        let mut follow = Follow::start(&[&first, &second])?;
        holds_become(&follow, &first, true)?;
        holds_become(&follow, &second, true)?;
        follow.release(0)?;
        holds_become(&follow, &first, false)?;
        holds_become(&follow, &second, true)?;
        fs::write(first.join("stale.json"), "x").unwrap();
        write_is_seen(&mut follow, 1, &second, "fresh.json")?;
        follow.listen(QUIET);
        if follow.count(&changed(0, "stale.json")) > 0 {
            return Err(format!("the released folder still reports: {:?}", follow.seen));
        }
        follow.release(1)?;
        holds_become(&follow, &second, false)?;
        follow.end()
    };
    let lost = || {
        let scratch = Scratch::new();
        let folder = scratch.folder("reviews");
        let mut follow = Follow::start(&[&folder])?;
        let since = Instant::now();
        fs::remove_dir(&folder).unwrap();
        follow.wait(since, AGAIN, &["lost 0".to_string()])?;
        follow.release(0)?;
        make_again(&folder);
        fs::write(folder.join("late.json"), "x").unwrap();
        let told = follow.listen(AGAIN + QUIET);
        if !told.is_empty() {
            return Err(format!("a released folder was watched again: {told:?}"));
        }
        follow.end()
    };
    check(vec![("a watch released", release()), ("released while lost", lost())]);
}
