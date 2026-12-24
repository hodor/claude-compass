//! Paths read as Python's `pathlib` and `os.path` read them.

use std::collections::HashMap;
use std::ffi::{OsStr, OsString};
use std::fs;
use std::path::{Component, Path, PathBuf};

use crate::fault;
use crate::pyvalue::{from_os, to_os};

fn is_separator(c: char) -> bool {
    c == '/' || (cfg!(windows) && c == '\\')
}

/// `path` without the `\\?\` that Windows puts before a resolved path.
pub fn plain(path: PathBuf) -> PathBuf {
    match path.to_str().and_then(|text| text.strip_prefix(r"\\?\")) {
        Some(rest) if !rest.starts_with("UNC\\") => PathBuf::from(rest),
        _ => path,
    }
}

/// `(drive, rest)` of a path whose second character is a colon.
fn split_drive(path: &str) -> Option<(&str, &str)> {
    let mut chars = path.chars();
    if chars.next()? == '\0' {
        chars.next()?;
    }
    let after = chars.as_str().strip_prefix(':')?;
    Some((&path[..path.len() - after.len()], after))
}

/// `path` after its drive, or the server and share of a network path.
fn skip_root(path: &str) -> &str {
    let bytes = path.as_bytes();
    let separator = |at: usize| matches!(bytes.get(at), Some(b'/' | b'\\'));
    if !separator(0) {
        return split_drive(path).map_or(path, |(_, rest)| rest);
    }
    if !separator(1) {
        return path;
    }
    let unc = bytes.len() >= 8
        && bytes[..8]
            .iter()
            .zip(br"\\?\UNC\")
            .all(|(&a, b)| (if a == b'/' { b'\\' } else { a }).eq_ignore_ascii_case(b));
    let after = |from: usize| path[from..].find(is_separator).map(|at| from + at + 1);
    after(if unc { 8 } else { 2 }).and_then(after).map_or("", |at| &path[at..])
}

/// `PurePath(path).name`.
pub fn name(path: &str) -> &str {
    let rest = if cfg!(windows) { skip_root(path) } else { path };
    rest.split(is_separator).rfind(|part| !part.is_empty() && *part != ".").unwrap_or("")
}

/// `base / file`, where `base` is a resolved folder.
pub fn join(base: &Path, file: &str) -> PathBuf {
    if cfg!(windows)
        && !file.starts_with(is_separator)
        && let Some((drive, rest)) = split_drive(file)
    {
        // A path relative to the drive of `base` continues `base`.
        let held = from_os(base.as_os_str());
        let same = split_drive(&held).is_some_and(|(held, _)| held.to_lowercase() == drive.to_lowercase());
        return if same && !rest.starts_with(is_separator) {
            base.join(to_os(rest))
        } else {
            PathBuf::from(to_os(file))
        };
    }
    base.join(to_os(file))
}

/// `os.path.normcase`: on Windows, one separator and the lower case of the
/// invariant locale.
#[cfg(windows)]
pub fn normcase(path: &OsStr) -> OsString {
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use std::ptr::null;

    use windows_sys::Win32::Globalization::{LCMAP_LOWERCASE, LCMapStringEx};

    let wide: Vec<u16> =
        path.encode_wide().map(|unit| if unit == u16::from(b'/') { u16::from(b'\\') } else { unit }).collect();
    // Lowercase keeps the length.
    let mut lower = vec![0; wide.len()];
    let length = i32::try_from(wide.len()).unwrap_or(0);
    let invariant = [0_u16];
    // SAFETY: the locale name ends in NUL, and both buffers hold `length` units.
    let written = unsafe {
        LCMapStringEx(
            invariant.as_ptr(),
            LCMAP_LOWERCASE,
            wide.as_ptr(),
            length,
            lower.as_mut_ptr(),
            length,
            null(),
            null(),
            0,
        )
    };
    OsString::from_wide(if written == length { &lower } else { &wide })
}

#[cfg(not(windows))]
pub fn normcase(path: &OsStr) -> OsString {
    path.to_os_string()
}

/// The names in a folder, each with whether it is a link.
type Names = HashMap<OsString, bool>;

fn list_names(folder: &Path) -> Names {
    fault::tick();
    fs::read_dir(folder)
        .into_iter()
        .flatten()
        .filter_map(Result::ok)
        .map(|entry| (entry.file_name(), entry.file_type().is_ok_and(|kind| kind.is_symlink())))
        .collect()
}

/// The most links followed from one that names nothing, which ends a ring.
const HOPS: usize = 40;

/// `path` with no `.`, and with `up` with each `..` taking the part before it.
pub fn collapse(path: &Path, up: bool) -> PathBuf {
    let mut out = PathBuf::new();
    for part in path.components() {
        match part {
            Component::CurDir => {}
            Component::ParentDir if up => {
                out.pop();
            }
            other => out.push(other.as_os_str()),
        }
    }
    out
}

/// The end of the links from `path`, a path the file system cannot open; `path`
/// itself when it is no link.
fn read_links(mut path: PathBuf) -> PathBuf {
    for _ in 0..HOPS {
        fault::tick();
        let Ok(target) = fs::read_link(&path) else {
            break;
        };
        path = plain(collapse(&path.parent().map_or_else(|| target.clone(), |parent| parent.join(&target)), true));
    }
    path
}

/// Resolves the paths of one reading, listing each folder once.
#[derive(Default)]
pub struct Resolver(HashMap<PathBuf, Names>);

impl Resolver {
    /// The form two paths of one document share:
    /// `os.path.normcase(Path(path).resolve())`.
    pub fn key(&mut self, path: &Path) -> OsString {
        normcase(self.real(path).as_os_str())
    }

    /// `Path(path).resolve()`.
    pub fn real(&mut self, path: &Path) -> PathBuf {
        // Windows takes `..` from the path as written, before any link is followed.
        self.resolve(&collapse(path, cfg!(windows)))
    }

    /// `os.path.realpath` of a path with no `.`: the file system's own path for
    /// the longest part of it that opens, and the rest as written. A `..`
    /// leaves the folder that the path before it resolves to.
    fn resolve(&mut self, path: &Path) -> PathBuf {
        let mut real = PathBuf::new();
        for part in path.components() {
            match part {
                Component::Prefix(_) | Component::CurDir => real.push(part.as_os_str()),
                Component::RootDir => {
                    real.push(part.as_os_str());
                    fault::tick();
                    real = fs::canonicalize(&real).map(plain).unwrap_or(real);
                }
                Component::ParentDir => {
                    real.pop();
                }
                Component::Normal(name) => {
                    if !self.0.contains_key(&real) {
                        self.0.insert(real.clone(), list_names(&real));
                    }
                    let plain_entry = self.0[&real].get(name) == Some(&false);
                    real.push(name);
                    // A link, another spelling of a listed name, or a name that
                    // is not there is put to the file system.
                    if !plain_entry {
                        fault::tick();
                        real = match fs::canonicalize(&real) {
                            Ok(found) => plain(found),
                            Err(_) => read_links(real),
                        };
                    }
                }
            }
        }
        real
    }
}
