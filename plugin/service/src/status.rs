//! The status of a review: what Compass does with it, and when time alone may
//! change that.

use std::ffi::OsString;
use std::io;

/// `parity status <vault> --now <seconds>`.
/// TODO: print the status of each review of the vault.
pub fn print_statuses(_: &[OsString]) -> Option<io::Result<()>> {
    None
}
