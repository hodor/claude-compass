//! The Markdown record beside a page, read and saved. A save says which text it
//! was made from, and a record that holds another one by then is left as it is.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::Instant;

use sha2::{Digest, Sha256};

use crate::fault;
use crate::locks::{Draft, Fault, LOCK_TIME, REST, name_error, name_of, persist, refusal, unique_end, write_bytes};
use crate::proof::hex;
use crate::pyvalue::{Form, Value, codes, dumps, hold};
use crate::routes::Call;
use crate::server::decode_query;
use crate::waiting::{Reader, Request, strip};
use crate::writes::{
    POSITION, answer_review, find_review, list_folder, open_answered, read_digits, read_named, read_object,
    read_position, refuse, refuse_unread,
};

/// The files that a save of this process has the turn for, each by its volume
/// and number.
static SAVING: Mutex<Vec<(u64, u64)>> = Mutex::new(Vec::new());

/// The refusal of a record `path` that `error` keeps from being `done`, read or
/// written.
#[cold]
#[inline(never)]
fn refuse_error(done: &str, path: &Path, error: &io::Error) -> Fault {
    refusal(503, &format!("the record could not be {done} ({})", name_error(error, path)))
}

fn cannot_read(path: &Path) -> impl Fn(io::Error) -> Fault {
    move |error| refuse_error("read", path, &error)
}

fn cannot_write(path: &Path) -> impl Fn(io::Error) -> Fault {
    move |error| refuse_error("written", path, &error)
}

fn is_changed() -> Fault {
    refusal(409, "the record changed since this page loaded it")
}

fn digest(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

/// The record of the listed document at `position`: the `.md` beside a page, the
/// document itself when it is Markdown.
fn find_record(reader: &mut Reader<'_>, request: &Request, position: usize) -> Result<PathBuf, Fault> {
    let places = reader.locate(request, position).zip(reader.resolve(request.surface, &request.files[0]));
    let Some((document, first)) = places else {
        return refuse(404, "the review's documents cannot be placed");
    };
    let extension = document.extension().unwrap_or_default().to_ascii_lowercase();
    if extension != "html" && extension != "md" {
        return refuse(404, "only a Markdown record opens in an editor");
    }
    let record = if extension == "html" { document.with_extension("md") } else { document };
    let record = reader.resolver.real(&record);
    // The folder that the paths of the request start from.
    let root = first.ancestors().nth(request.files[0].split('/').count()).unwrap_or(Path::new(""));
    let (key, root) = (reader.resolver.key(&record), reader.resolver.key(root));
    if !Path::new(&key).starts_with(&root) {
        return refuse(404, "the record is outside the project");
    }
    fault::tick();
    if !record.is_file() {
        return refuse(404, "no record beside this document");
    }
    Ok(record)
}

/// The position that `query` names by its one field `document`.
fn read_query(query: &str) -> Option<usize> {
    let mut fields = query.split('&').filter(|field| !field.is_empty());
    let (name, value) = fields.next()?.split_once('=')?;
    if fields.next().is_some() || decode_query(name) != b"document" {
        return None;
    }
    read_digits(&decode_query(value))
}

/// `GET /r/<id>/<token>/record?document=<i>`: the text of a record and the hash
/// of its bytes.
pub fn load(call: &mut Call<'_>) -> Result<String, Fault> {
    let files = &mut call.ground.memory.files;
    let listing = list_folder(files)?;
    let mut reader = files.read(&listing);
    let (_, request) = find_review(&mut reader, &call.address.id)?;
    let position = read_query(&call.request.query).ok_or_else(|| refusal(400, POSITION))?;
    if position >= request.files.len() {
        return refuse(404, "the review has no such document");
    }
    let record = find_record(&mut reader, &request, position)?;
    fault::tick();
    let data = fs::read(&record).map_err(cannot_read(&record))?;
    let hash = digest(&data);
    let text = String::from_utf8(data).map_err(|_| refusal(422, "the record is not UTF-8 text"))?;
    let text = dumps(&Value::Str(hold(text)), Form::Line).unwrap_or_default();
    Ok(format!("{{\"type\": \"record\", \"document\": {position}, \"text\": {text}, \"hash\": \"{hash}\"}}"))
}

/// `POST /r/<id>/<token>/record`: replaces the record by a text, when it still
/// has the hash `base`.
pub fn save(call: &mut Call<'_>) -> Result<String, Fault> {
    let (name, request, body) = open_answered(call)?;
    let body = read_object(body, &["base", "document", "text"], true)?;
    let position = read_position(&body, &request)?;
    let (Some(text), Some(base)) = (read_named(&body, "text"), read_named(&body, "base")) else {
        return refuse(400, "text and base are strings");
    };
    if strip(text).is_empty() {
        return refuse(400, "an empty text would empty the record");
    }
    if !base.is_ascii() {
        return refuse(400, "base is the hash the record was loaded with");
    }
    let Some(text) = codes(text).map(char::from_u32).collect::<Option<String>>() else {
        return refuse(400, "the text is not valid Unicode");
    };
    let mut saving = None;
    answer_review(&mut call.ground.memory.files, &name, false, &mut |reader| {
        let record = find_record(reader, &request, position)?;
        if saving.is_none() {
            let begun = Instant::now();
            saving = Some(Saving::take(&record)?);
            if begun.elapsed() >= REST {
                // The folder is listed again, with the turn kept.
                reader.waited = Some(format!("{} is held open by another process", name_of(&record)));
            }
        }
        reader.decide(true);
        if reader.compass_works(&name) {
            return refuse(409, "Compass is working on your send");
        }
        refuse_unread(reader)?;
        let hash = replace(&record, text.as_bytes(), base)?;
        Ok(format!("{{\"type\": \"saved\", \"document\": {position}, \"hash\": \"{hash}\"}}"))
    })
}

/// The turn of this process to save one file, whichever of its names a review
/// gives it.
struct Saving((u64, u64));

impl Saving {
    fn take(path: &Path) -> Result<Self, Fault> {
        let (file, _) = identify(path).map_err(cannot_read(path))?;
        let until = Instant::now() + LOCK_TIME;
        loop {
            let mut held = SAVING.lock().unwrap_or_else(PoisonError::into_inner);
            if !held.contains(&file) {
                held.push(file);
                return Ok(Self(file));
            }
            drop(held);
            if Instant::now() > until {
                return Err(Fault::late(path));
            }
            fault::rest(REST);
        }
    }
}

impl Drop for Saving {
    fn drop(&mut self) {
        SAVING.lock().unwrap_or_else(PoisonError::into_inner).retain(|file| *file != self.0);
    }
}

/// The volume and the number of the file `path`, which its names share, and how
/// many names it has.
fn identify(path: &Path) -> io::Result<((u64, u64), u64)> {
    let mut found = Default::default();
    persist(&mut || {
        found = look_at(path)?;
        Ok(())
    })?;
    Ok(found)
}

#[cfg(windows)]
fn look_at(path: &Path) -> io::Result<((u64, u64), u64)> {
    use std::os::windows::io::AsRawHandle;

    use windows_sys::Win32::Storage::FileSystem::{BY_HANDLE_FILE_INFORMATION, GetFileInformationByHandle};

    let file = File::open(path)?;
    let mut held = BY_HANDLE_FILE_INFORMATION::default();
    // SAFETY: the handle is that of an open file, and `held` is a whole structure.
    if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut held) } == 0 {
        return Err(io::Error::last_os_error());
    }
    let number = u64::from(held.nFileIndexHigh) << 32 | u64::from(held.nFileIndexLow);
    Ok(((held.dwVolumeSerialNumber.into(), number), held.nNumberOfLinks.into()))
}

#[cfg(not(windows))]
fn look_at(path: &Path) -> io::Result<((u64, u64), u64)> {
    use std::os::unix::fs::MetadataExt;

    let held = fs::metadata(path)?;
    Ok(((held.dev(), held.ino()), held.nlink()))
}

/// Puts `data` in the file `path`, whose bytes have the hash `base`; the hash of
/// what the file then holds. A file with one name is replaced by a new one; one
/// with several is written in place, so that each name shows it, with a copy of
/// its old bytes beside it until the disk has the new ones.
fn replace(path: &Path, data: &[u8], base: &str) -> Result<String, Fault> {
    let (_, names) = identify(path).map_err(cannot_read(path))?;
    let old = read_whole(path).map_err(cannot_read(path))?;
    if digest(&old) != base {
        return Err(is_changed());
    }
    let (end, held) = if names > 1 { (".compass-backup", &*old) } else { (".compass-save", data) };
    let beside = unique_end(end).map(|end| path.with_file_name(format!(".{}{end}", name_of(path))));
    let beside = beside.and_then(|beside| Draft::write(beside, held, true)).map_err(cannot_write(path))?;
    if names > 1 {
        let mut file = open_unchanged(path, base)?;
        // It stays when this process ends or fails before the disk has the new text.
        let backup = beside.keep();
        if let Err(error) = write_over(path, &mut file, data) {
            let kept = name_of(&backup);
            let why = name_error(&error, path);
            let words = format!("the record may be half written; its old text is kept in {kept} ({why})");
            return Err(refusal(503, &format!("the record could not be written ({words})")));
        }
        drop(file);
        drop(Draft(backup));
    } else {
        let mut is_stale = false;
        let moved = persist(&mut || {
            // Another program that held the file may have written to it.
            is_stale = digest(&fs::read(path)?) != base;
            if is_stale { Ok(()) } else { fs::rename(&beside.0, path) }
        });
        moved.map_err(cannot_write(path))?;
        if is_stale {
            return Err(is_changed());
        }
    }
    // The text is saved, whether or not another program lets it be read back.
    Ok(read_whole(path).map_or_else(|_| digest(data), |held| digest(&held)))
}

fn read_whole(path: &Path) -> io::Result<Vec<u8>> {
    let mut held = Vec::new();
    persist(&mut || {
        held = fs::read(path)?;
        Ok(())
    })?;
    Ok(held)
}

/// The file `path`, opened to be written in place, whose bytes still have the
/// hash `base`.
fn open_unchanged(path: &Path, base: &str) -> Result<File, Fault> {
    let (mut opened, mut hash) = (None, Sha256::new());
    let read = persist(&mut || {
        hash.reset();
        let file = opened.insert(OpenOptions::new().read(true).write(true).open(path)?);
        let mut part = [0; 4096];
        loop {
            match file.read(&mut part) {
                Ok(0) => return Ok(()),
                Ok(count) => hash.update(&part[..count]),
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => return Err(error),
            }
        }
    });
    read.map_err(cannot_write(path))?;
    opened.filter(|_| hex(&hash.finalize()) == base).ok_or_else(is_changed)
}

/// Puts `data` in place of the bytes of `file`, opened from `path`, and has the
/// disk take it.
fn write_over(path: &Path, file: &mut File, data: &[u8]) -> io::Result<()> {
    file.rewind()?;
    fault::tick();
    write_bytes(path, file, data)?;
    file.set_len(data.len() as u64)?;
    fault::tick();
    file.sync_all()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_query_names_one_document() {
        for (query, wanted) in [
            ("document=0", Some(0)),
            ("&document=%30012&", Some(12)),
            ("", None),
            ("document", None),
            ("document=", None),
            ("document=1234567", None),
            ("document=0&document=0", None),
            ("document=0&x", None),
            ("documents=0", None),
        ] {
            assert_eq!(read_query(query), wanted, "{query:?}");
        }
    }

    #[test]
    fn a_text_written_while_a_save_waited_is_left() {
        let folder = std::env::temp_dir().join(format!("crs-record-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        let (one, two) = (folder.join("a.md"), folder.join("b.md"));
        fs::write(&one, "new words").unwrap();
        fs::hard_link(&one, &two).unwrap();
        let base = digest(b"old words");
        assert_eq!(open_unchanged(&one, &base).err().map(|fault| fault.status), Some(409));
        assert_eq!(replace(&one, b"mine", &base).err().map(|fault| fault.status), Some(409));
        assert_eq!(fs::read(&two).unwrap(), b"new words");
        assert_eq!(replace(&one, b"mine", &digest(b"new words")).ok(), Some(digest(b"mine")));
        assert_eq!(fs::read(&two).unwrap(), b"mine");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 2, "a file is left beside the record");
        fs::remove_dir_all(&folder).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_held_record_of_several_names_is_left_with_no_copy_beside_it() {
        use std::os::windows::fs::OpenOptionsExt;

        let folder = std::env::temp_dir().join(format!("crs-record-held-{}", std::process::id()));
        fs::create_dir_all(&folder).unwrap();
        let (one, two) = (folder.join("a.md"), folder.join("b.md"));
        fs::write(&one, "old").unwrap();
        fs::hard_link(&one, &two).unwrap();
        // Shared for reading alone, as an editor holds a file.
        let held = OpenOptions::new().read(true).share_mode(1).open(&two).unwrap();
        assert_eq!(replace(&one, b"mine", &digest(b"old")).err().map(|fault| fault.status), Some(503));
        drop(held);
        assert_eq!(fs::read(&one).unwrap(), b"old");
        assert_eq!(fs::read_dir(&folder).unwrap().count(), 2, "a file is left beside the record");
        fs::remove_dir_all(&folder).unwrap();
    }
}
