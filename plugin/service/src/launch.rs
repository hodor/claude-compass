//! The start of a program on Windows. One call covers what the service starts:
//! a program or a batch file, one folder for it, and no window, input or
//! output.

use std::ffi::OsStr;
use std::fs::OpenOptions;
use std::io;
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::ExitStatusExt;
use std::path::Path;
use std::process::ExitStatus;
use std::ptr::{null, null_mut};

use crate::pypath::plain;
use windows_sys::Win32::Foundation::{HANDLE_FLAG_INHERIT, MAX_PATH, SetHandleInformation, TRUE, WAIT_OBJECT_0};
use windows_sys::Win32::System::SystemInformation::GetSystemDirectoryW;
use windows_sys::Win32::System::Threading::{
    CREATE_NO_WINDOW, CreateProcessW, GetExitCodeProcess, INFINITE, PROCESS_INFORMATION, STARTF_USESTDHANDLES,
    STARTUPINFOW, WaitForSingleObject,
};

/// The code of an ASCII character in UTF-16.
const fn unit(c: char) -> u16 {
    c as u16
}

/// The characters that a batch file gets without quotes, beside the letters,
/// the digits and those past ASCII.
const UNQUOTED: &str = r"#$*+-./:?@\_";

/// Appends `text` between quotes, as the C runtime of a program reads one
/// argument back. In the command line of a batch file, `cmd` would put the
/// value of a variable in the place of `%name%`; a reference to an empty part
/// of `cd` after each `%` leaves the name as it is.
fn push_quoted(line: &mut Vec<u16>, text: &OsStr, is_batch: bool) {
    line.push(unit('"'));
    let mut backslashes = 0;
    for code in text.encode_wide() {
        backslashes = if code == unit('\\') { backslashes + 1 } else { 0 };
        if is_batch && code == unit('%') {
            line.extend("%%cd:~,".encode_utf16());
        }
        line.push(code);
    }
    // Before the quote a backslash stands for itself only when it is doubled.
    line.extend(std::iter::repeat_n(unit('\\'), backslashes));
    line.push(unit('"'));
}

/// `program` as the system starts one whose path is too long for a plain one.
fn lengthen(program: Vec<u16>) -> Vec<u16> {
    const NETWORK: [u16; 2] = [unit('\\'); 2];
    if program.len() < MAX_PATH as usize {
        return program;
    }
    let (start, rest) = match program.strip_prefix(&NETWORK) {
        Some([mark, ..]) if *mark == unit('?') || *mark == unit('.') => ("", &program[..]),
        Some(rest) => (r"\\?\UNC\", rest),
        None => (r"\\?\", &program[..]),
    };
    start.encode_utf16().chain(rest.iter().copied()).collect()
}

/// The program that `CreateProcessW` starts for `program`, ended by a NUL, and
/// its command line, ended by one too.
fn write_command(program: &Path, folder: &Path) -> io::Result<(Vec<u16>, Vec<u16>)> {
    // `cmd` takes no path that starts with `\\?\`.
    let program = std::path::absolute(plain(program.to_path_buf()))?;
    let ending = program.extension().unwrap_or_default();
    let is_batch = ending.eq_ignore_ascii_case("cmd") || ending.eq_ignore_ascii_case("bat");
    let mut line = Vec::new();
    let mut started = lengthen(program.as_os_str().encode_wide().collect());
    if is_batch {
        started = vec![0; MAX_PATH as usize];
        // SAFETY: the buffer holds as many characters as the call is told.
        let length = unsafe { GetSystemDirectoryW(started.as_mut_ptr(), MAX_PATH) } as usize;
        if length == 0 || length >= started.len() {
            return Err(io::Error::last_os_error());
        }
        started.truncate(length);
        started.extend("\\cmd.exe".encode_utf16());
        line.extend("cmd.exe /e:ON /v:OFF /d /c \"".encode_utf16());
    }
    push_quoted(&mut line, program.as_os_str(), is_batch);
    line.push(unit(' '));
    // A batch file sees the quotes, so it gets them only where `cmd` needs them.
    let is_bare = |c: char| !c.is_ascii() || c.is_ascii_alphanumeric() || UNQUOTED.contains(c);
    let text = folder.to_string_lossy();
    if is_batch && text.chars().all(is_bare) && !text.ends_with('\\') {
        line.extend(folder.as_os_str().encode_wide());
    } else {
        push_quoted(&mut line, folder.as_os_str(), is_batch);
    }
    if is_batch {
        line.push(unit('"'));
    }
    if started.contains(&0) || line.contains(&0) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    started.push(0);
    line.push(0);
    Ok((started, line))
}

/// Runs `program` with `folder` as its one argument, to its end.
pub fn run(program: &Path, folder: &Path) -> io::Result<ExitStatus> {
    let (started, mut line) = write_command(program, folder)?;
    let nothing = OpenOptions::new().read(true).write(true).open("NUL")?;
    let handle = nothing.as_raw_handle();
    // SAFETY: both structures are plain numbers and pointers, for which zeros are valid.
    let (mut startup, mut process): (STARTUPINFOW, PROCESS_INFORMATION) = unsafe { std::mem::zeroed() };
    startup.cb = size_of::<STARTUPINFOW>() as u32;
    startup.dwFlags = STARTF_USESTDHANDLES;
    (startup.hStdInput, startup.hStdOutput, startup.hStdError) = (handle, handle, handle);
    // SAFETY: `handle` is open until this function ends, both texts end in a
    // NUL and outlive the call, and every null pointer is one the call allows.
    let done = unsafe {
        SetHandleInformation(handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT) != 0
            && CreateProcessW(
                started.as_ptr(),
                line.as_mut_ptr(),
                null(),
                null(),
                TRUE,
                CREATE_NO_WINDOW,
                null(),
                null_mut::<u16>(),
                &startup,
                &mut process,
            ) != 0
    };
    if !done {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: the call made both handles, and nothing else owns them.
    let owned = unsafe { [process.hProcess, process.hThread].map(|handle| OwnedHandle::from_raw_handle(handle)) };
    let mut code = 0;
    // SAFETY: `owned` keeps the handle open and `code` outlives the call.
    let ended = unsafe {
        WaitForSingleObject(owned[0].as_raw_handle(), INFINITE) == WAIT_OBJECT_0
            && GetExitCodeProcess(owned[0].as_raw_handle(), &mut code) != 0
    };
    if ended { Ok(ExitStatus::from_raw(code)) } else { Err(io::Error::last_os_error()) }
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;
    use std::process::{Command, Stdio};

    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("crs-launch-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        root
    }

    /// The command line that starts `program` for `folder`.
    fn line_of(program: &str, folder: &str) -> String {
        let (_, line) = write_command(Path::new(program), Path::new(folder)).unwrap();
        String::from_utf16(&line[..line.len() - 1]).unwrap()
    }

    #[test]
    fn a_program_gets_its_folder_as_one_argument() {
        assert_eq!(line_of(r"C:\an app\code.exe", r"D:\a b%x%"), r#""C:\an app\code.exe" "D:\a b%x%""#);
        // A backslash before the quote would make the quote a part of the folder.
        assert_eq!(line_of(r"C:\code.exe", r"D:\"), r#""C:\code.exe" "D:\\""#);
    }

    #[test]
    fn a_program_starts_from_a_path_of_either_form_and_any_length() {
        let root = scratch("paths");
        let folder = root.join("a").join("b".repeat(130)).join("c".repeat(130));
        fs::create_dir_all(&folder).unwrap();
        let long = folder.join("own.exe");
        assert!(long.as_os_str().len() > MAX_PATH as usize);
        fs::copy(std::env::current_exe().unwrap(), &long).unwrap();
        assert!(run(&long, Path::new("no test has this name")).unwrap().success());
        let batch = root.join("an editor.cmd");
        fs::write(&batch, "@exit /b 4\r\n").unwrap();
        let verbatim = PathBuf::from(format!(r"\\?\{}", batch.display()));
        assert_eq!(run(&verbatim, &root).unwrap().code(), Some(4));
        let network: Vec<u16> = format!(r"\\server\{}", "d".repeat(300)).encode_utf16().collect();
        assert!(String::from_utf16(&lengthen(network)).unwrap().starts_with(r"\\?\UNC\server\d"));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn a_batch_file_gets_what_the_standard_library_gives_it() {
        let root = scratch("batch");
        for ending in ["cmd", "bat"] {
            let program = root.join(format!("an editor.{ending}"));
            // What stands behind the name of the file, and the end of its input.
            fs::write(&program, "@echo off\r\n>>\"%~dp0told.txt\" echo %1\r\nset /p more=\r\nexit /b 3\r\n").unwrap();
            for name in ["plain", "a b", "a&b", "x^y", "100%PATH%", "%", "(a)!b!", "a,b;c=d", "it's"] {
                let folder = root.join(name);
                let mut told = Vec::new();
                for by_library in [false, true] {
                    let status = if by_library {
                        use std::os::windows::process::CommandExt;
                        let mut command = Command::new(&program);
                        command.arg(&folder).creation_flags(CREATE_NO_WINDOW);
                        command.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).status()
                    } else {
                        run(&program, &folder)
                    };
                    assert_eq!(status.unwrap().code(), Some(3), "{name}");
                    let file = root.join("told.txt");
                    told.push(fs::read(&file).unwrap());
                    fs::remove_file(&file).unwrap();
                }
                assert_eq!(told[0], told[1], "{name}: {:?}", told.iter().map(|t| String::from_utf8_lossy(t)));
            }
        }
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn a_program_runs_to_its_end_and_one_that_is_not_there_is_an_error() {
        // This program, asked for the tests of a name that none has.
        let own = std::env::current_exe().unwrap();
        assert!(run(&own, Path::new("no test has this name")).unwrap().success());
        let gone = run(&own.with_file_name("not there.exe"), Path::new("x")).unwrap_err();
        assert_eq!(gone.kind(), io::ErrorKind::NotFound);
    }
}
