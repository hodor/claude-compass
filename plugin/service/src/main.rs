//! `compass-review-service`, the review service of Compass.
//!
//! `serve --home <folder> --port <n>` answers HTTP on the loopback port `n`,
//! the main port, with `<folder>`, the Compass home, as its working folder, and
//! serves each project attached to it on a port of that project's own, given
//! from `COMPASS_REVIEW_PORT` on.
//! `parity waiting <vault>` prints the reviews of one `.compass` folder that
//! wait on the human, as `[{"id", "title"}]`. `parity open <vault>` prints the
//! reviews of it that are not over, with the time age ends each, as
//! `[{"id", "ends"}]`. `parity json <file>` prints the forms in which the
//! service writes the JSON value of each line of `<file>`. `selftest watch <folder>` runs the cases of the folder
//! watch inside `<folder>`, and `selftest follow <folder>...` writes what the
//! watches of the folders report. `--version` prints the protocol number and
//! the code stamp of the build.

mod alnum;
mod apart;
mod assets;
mod bar;
mod calls;
mod entities;
mod events;
mod fault;
mod home;
mod http;
#[cfg(windows)]
mod launch;
mod locks;
mod order;
mod pages;
mod parity;
mod pending;
mod posts;
mod project;
mod projects;
mod proof;
mod pypath;
mod pytext;
mod pyvalue;
mod queue;
mod record;
mod records;
mod reload;
mod review;
mod routes;
mod rows;
mod selftest;
mod server;
mod session;
mod status;
mod timers;
mod viewers;
mod waiting;
mod waitlist;
mod watch;
mod writes;

use std::env;
use std::ffi::OsString;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Duration;

/// Rises each time the way clients talk to the service changes.
pub const PROTOCOL: u32 = 1;
/// The first port a project can be given, unless `COMPASS_REVIEW_PORT` names one.
const FIRST_PORT: u16 = 8770;

/// The usage text, with a line for each command of `parity`.
fn usage() -> String {
    let start = "usage: compass-review-service serve --home <folder> --port <n>
                              [--watch-release-seconds <s>] [--idle-release-seconds <s>]
";
    let mut text = String::from(start);
    for (name, args, _) in parity::COMMANDS {
        text.push_str(&format!("       compass-review-service parity {name} {args}\n"));
    }
    text + "       compass-review-service selftest watch <folder>
       compass-review-service selftest follow <folder>...
       compass-review-service --version"
}

/// The code stamp that `build.py` compiles in: the commit, its time in seconds
/// since the epoch, and for a build of uncommitted sources the time of their
/// newest edit.
pub struct Stamp {
    pub commit: &'static str,
    pub time: u64,
    pub edited: Option<u64>,
}

impl Stamp {
    fn built() -> Self {
        let number = |text: Option<&str>| text.and_then(|text| text.parse().ok());
        Self {
            commit: option_env!("COMPASS_STAMP_COMMIT").unwrap_or("unknown"),
            time: number(option_env!("COMPASS_STAMP_TIME")).unwrap_or(0),
            edited: number(option_env!("COMPASS_STAMP_EDITED")),
        }
    }
}

/// The protocol number and the code stamp.
fn version_text() -> String {
    let Stamp { commit, time, edited } = Stamp::built();
    let mut text = format!("compass-review-service\nprotocol {PROTOCOL}\ncommit {commit} {time}\n");
    if let Some(edited) = edited {
        text.push_str(&format!("edited {edited}\n"));
    }
    text
}

/// The port `COMPASS_REVIEW_PORT` holds, else `FIRST_PORT`.
fn first_port() -> u16 {
    let named = env::var("COMPASS_REVIEW_PORT").ok();
    named.and_then(|text| text.trim().parse().ok()).filter(|port| *port > 0).unwrap_or(FIRST_PORT)
}

fn parse_serve(args: &[OsString]) -> Option<server::Options> {
    let (mut home, mut port) = (None, None);
    let mut times = timers::Times::default();
    let seconds = |value: &OsString| {
        let seconds = value.to_str()?.parse::<u32>().ok().filter(|seconds| *seconds > 0)?;
        Some(Duration::from_secs(seconds.into()))
    };
    for pair in args.chunks(2) {
        let [flag, value] = pair else {
            return None;
        };
        match flag.to_str()? {
            "--home" => home = Some(PathBuf::from(value)),
            "--port" => port = Some(value.to_str()?.parse::<u16>().ok().filter(|port| *port > 0)?),
            "--watch-release-seconds" => times.watch = seconds(value)?,
            "--idle-release-seconds" => times.release = seconds(value)?,
            _ => return None,
        }
    }
    Some(server::Options { home: home?, port: port?, first_port: first_port(), times, stamp: Stamp::built() })
}

fn print(text: &str) -> io::Result<()> {
    let mut out = io::stdout().lock();
    out.write_all(text.as_bytes())?;
    out.flush()
}

fn run(args: &[OsString]) -> Option<io::Result<()>> {
    let (first, rest) = args.split_first()?;
    match (first.to_str()?, rest) {
        ("serve", _) => Some(server::run(parse_serve(rest)?)),
        ("parity", _) => parity::run(rest),
        ("selftest", [what, folder]) if what == "watch" => Some(selftest::watch(Path::new(folder))),
        ("selftest", [what, folders @ ..]) if what == "follow" && !folders.is_empty() => {
            Some(selftest::follow(folders))
        }
        ("--version", []) => Some(print(&version_text())),
        _ => None,
    }
}

fn main() -> ExitCode {
    let args: Vec<OsString> = env::args_os().skip(1).collect();
    match run(&args) {
        Some(Ok(())) => ExitCode::SUCCESS,
        Some(Err(error)) => {
            eprintln!("compass-review-service: {error}");
            ExitCode::FAILURE
        }
        None => {
            eprintln!("{}", usage());
            ExitCode::from(2)
        }
    }
}
