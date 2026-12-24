//! The commands `parity <name> <argument>...`, which print what the service
//! reads or writes, for a comparison with the Python modules it follows.

use std::ffi::OsString;
use std::io;
use std::path::Path;

use crate::waiting::Project;
use crate::{print, status};

/// Runs a command with its arguments, None when they are not those it takes.
type Run = fn(&[OsString]) -> Option<io::Result<()>>;

/// Each command: its name, the arguments it takes, and what runs it.
pub const COMMANDS: &[(&str, &str, Run)] = &[
    ("waiting", "<vault>", print_waiting),
    ("open", "<vault>", print_open),
    ("status", "<vault> --now <seconds>", status::print_statuses),
];

/// Runs the command `args` names, None when there is none or its arguments are
/// wrong.
pub fn run(args: &[OsString]) -> Option<io::Result<()>> {
    let (name, rest) = args.split_first()?;
    let (.., run) = COMMANDS.iter().find(|(held, ..)| name == held)?;
    run(rest)
}

fn print_waiting(args: &[OsString]) -> Option<io::Result<()>> {
    let [vault] = args else {
        return None;
    };
    Some(print(&Project::open(Path::new(vault)).format_waiting()))
}

fn print_open(args: &[OsString]) -> Option<io::Result<()>> {
    let [vault] = args else {
        return None;
    };
    Some(print(&Project::open(Path::new(vault)).format_open()))
}
