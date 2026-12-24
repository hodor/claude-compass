//! The scripts, styles and words that the service shows, which
//! `web.write_assets` writes and a client places in the Compass home:
//! `service/assets.json` names the folder `service/assets/<digest>/` that holds
//! them. That file is read for each page or bar and no asset is kept, so a
//! folder placed later is shown at the next request.

use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};

use crate::pyvalue::{self, Value};
use crate::{fault, order, records};

/// The assets of one Compass home.
pub struct Assets {
    /// The folder `service` of the Compass home.
    service: PathBuf,
    /// The digest of the folder shown last, and of the one shown before it,
    /// which open pages still load from.
    shown: Mutex<[String; 2]>,
}

/// The folder of the assets that one page or bar is made with.
pub struct Folder(PathBuf);

/// The names of the files that a bar loads. The two styles and the two scripts
/// are told apart by their sizes: the style of the band and the note layer are
/// in the longer ones alone.
#[allow(dead_code)]
pub struct BarFiles {
    pub style: String,
    /// The style of a bar that shows the band of a review at work.
    pub band_style: String,
    pub script: String,
    /// The script of the bar of a page to read.
    pub reading_script: String,
}

/// Whether `name` names a file in a folder, and nothing outside it.
fn is_file_name(name: &str) -> bool {
    !name.is_empty()
        && !name.starts_with('.')
        && name.bytes().all(|byte| byte.is_ascii_alphanumeric() || b".-".contains(&byte))
}

fn not_found() -> io::Error {
    io::Error::from(io::ErrorKind::NotFound)
}

impl Assets {
    /// The assets placed in the Compass home `home`.
    pub fn new(home: &Path) -> Self {
        Self { service: home.join("service"), shown: Mutex::default() }
    }

    /// The folder placed last. An error when none is placed.
    pub fn open(&self) -> io::Result<Folder> {
        fault::tick();
        let text = records::read_text(&self.service.join("assets.json"))?.ok_or_else(not_found)?;
        let record = pyvalue::loads(&text);
        let digest = record.as_ref().and_then(|record| record.get("digest")).and_then(Value::as_str);
        let digest = digest.filter(|digest| digest.len() == 64 && digest.bytes().all(|byte| byte.is_ascii_hexdigit()));
        let digest = digest.ok_or_else(not_found)?;
        let mut shown = self.shown.lock().unwrap_or_else(PoisonError::into_inner);
        if shown[0] != digest {
            shown.swap(0, 1);
            shown[0] = digest.to_string();
        }
        Ok(self.folder(digest))
    }

    fn folder(&self, digest: &str) -> Folder {
        Folder(self.service.join("assets").join(digest))
    }

    /// The file `name` of the folder placed last, or of the one shown before it.
    #[allow(dead_code)]
    pub fn open_file(&self, name: &str) -> io::Result<File> {
        self.open()?.open_file(name).or_else(|error| {
            let before = self.shown.lock().unwrap_or_else(PoisonError::into_inner)[1].clone();
            if before.is_empty() { Err(error) } else { self.folder(&before).open_file(name) }
        })
    }
}

impl Folder {
    pub fn open_file(&self, name: &str) -> io::Result<File> {
        fault::tick();
        if is_file_name(name) { File::open(self.0.join(name)) } else { Err(not_found()) }
    }

    /// The bytes of the file `name`.
    #[cfg_attr(not(feature = "fault-injection"), allow(dead_code))]
    pub fn read(&self, name: &str) -> io::Result<Vec<u8>> {
        fault::tick();
        if is_file_name(name) { fs::read(self.0.join(name)) } else { Err(not_found()) }
    }

    /// The names of the files that a bar loads.
    #[allow(dead_code)]
    pub fn list_bar_files(&self) -> io::Result<BarFiles> {
        fault::tick();
        let (mut styles, mut scripts) = (Vec::new(), Vec::new());
        for entry in fs::read_dir(&self.0)? {
            let entry = entry?;
            let name = entry.file_name().to_string_lossy().into_owned();
            let Some((digest, extension)) = name.split_once('.') else {
                continue;
            };
            if digest.len() != 16 || !digest.bytes().all(|byte| byte.is_ascii_hexdigit()) {
                continue;
            }
            match extension {
                "css" => styles.push((entry.metadata()?.len(), name)),
                "js" => scripts.push((entry.metadata()?.len(), name)),
                _ => {}
            }
        }
        order::sort(&mut styles);
        order::sort(&mut scripts);
        let (Ok([style, band_style]), Ok([reading_script, script])) =
            (<[_; 2]>::try_from(styles), <[_; 2]>::try_from(scripts))
        else {
            return Err(not_found());
        };
        Ok(BarFiles { style: style.1, band_style: band_style.1, script: script.1, reading_script: reading_script.1 })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn place(home: &Path, digest: char, files: &[(&str, &str)]) {
        let digest = digest.to_string().repeat(64);
        let folder = home.join("service").join("assets").join(&digest);
        fs::create_dir_all(&folder).unwrap();
        for (name, text) in files {
            fs::write(folder.join(name), text).unwrap();
        }
        fs::write(home.join("service").join("assets.json"), format!("{{\"digest\": \"{digest}\"}}")).unwrap();
    }

    #[test]
    fn a_file_of_the_folder_shown_before_is_found_and_one_outside_a_folder_is_not() {
        let home = std::env::temp_dir().join(format!("compass-assets-{}", std::process::id()));
        fs::create_dir_all(&home).unwrap();
        let assets = Assets::new(&home);
        assert!(assets.open().is_err() && assets.open_file("a.js").is_err());
        place(&home, 'a', &[("a.js", "1"), ("same.js", "1")]);
        assert_eq!(assets.open().unwrap().read("a.js").unwrap(), b"1");
        place(&home, 'b', &[("b.js", "2"), ("same.js", "2")]);
        assert!(assets.open().unwrap().read("a.js").is_err());
        assert!(assets.open_file("a.js").is_ok() && assets.open_file("b.js").is_ok());
        for name in ["", ".", "..", "../a.js", "a.js/", "..\\a.js", "c:a.js", ".hidden", "a.js\0"] {
            assert!(assets.open_file(name).is_err() && assets.open().unwrap().read(name).is_err(), "{name:?}");
        }
        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn the_committed_folder_tells_the_files_of_a_bar_apart() {
        let folder = Folder(Path::new(env!("CARGO_MANIFEST_DIR")).join("assets"));
        let files = folder.list_bar_files().unwrap();
        let holds = |name: &str, text: &str| String::from_utf8(folder.read(name).unwrap()).unwrap().contains(text);
        assert!(holds(&files.band_style, ".review-band") && !holds(&files.style, ".review-band"));
        assert!(holds(&files.script, "createWidgetRegistry") && !holds(&files.reading_script, "createWidgetRegistry"));
    }
}
