//! The commands `parity <name> <argument>...`, which print what the service
//! reads or writes, for a comparison with the Python modules it follows.

use std::ffi::OsString;
use std::path::Path;
use std::{fs, io};

use crate::pyvalue::{self, Form};
use crate::waiting::Project;
use crate::{print, status, waitlist};

/// Runs a command with its arguments, None when they are not those it takes.
type Run = fn(&[OsString]) -> Option<io::Result<()>>;

/// Each command: its name, the arguments it takes, and what runs it.
pub const COMMANDS: &[(&str, &str, Run)] = &[
    ("waiting", "<vault>", print_waiting),
    ("open", "<vault>", print_open),
    ("json", "<file>", print_json),
    ("status", "<vault> --now <seconds>", status::print_statuses),
    ("waitlist", "<vault> --now <seconds>", waitlist::answer_commands),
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
    Some(Project::open(Path::new(vault)).format_waiting().and_then(|list| print(&list)))
}

fn print_open(args: &[OsString]) -> Option<io::Result<()>> {
    let [vault] = args else {
        return None;
    };
    Some(Project::open(Path::new(vault)).format_open().and_then(|list| print(&list)))
}

/// `parity json <file>`: for each line of `<file>`, a JSON text, the forms in
/// which the service writes its value, and the `line` form of the value it reads
/// from a request body. A form is the line `<name> <n>`, its `n` bytes and a line
/// feed; one that does not exist is the line `<name> refused`.
fn print_json(args: &[OsString]) -> Option<io::Result<()>> {
    let [file] = args else {
        return None;
    };
    Some(fs::read_to_string(file).and_then(|texts| {
        let mut out = String::new();
        for text in texts.strip_suffix('\n').unwrap_or(&texts).split('\n') {
            let value = pyvalue::loads(text);
            let write = |form| value.as_ref().and_then(|value| pyvalue::dumps(value, form));
            let strict = pyvalue::loads_strict(text).and_then(|value| pyvalue::dumps(&value, Form::Line));
            let forms = [
                ("indent", write(Form::Indented)),
                ("line", write(Form::Line)),
                ("sorted", write(Form::Sorted)),
                ("strict", strict),
            ];
            for (name, form) in forms {
                out.push_str(&match form {
                    Some(form) => format!("{name} {}\n{form}\n", form.len()),
                    None => format!("{name} refused\n"),
                });
            }
        }
        print(&out)
    }))
}
