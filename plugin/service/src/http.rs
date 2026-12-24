//! Reading HTTP/1.1 requests and writing answers, within fixed limits. A
//! request whose end two readers could place differently is refused.

use std::io::Write;

/// The most bytes of a request head, the blank line that ends it included.
pub const MAX_HEAD: usize = 16 * 1024;
/// The most bytes of a request body.
pub const MAX_BODY: usize = 1024 * 1024;

const HEAD_END: &[u8] = b"\r\n\r\n";

pub struct Request {
    pub method: String,
    /// The target without its query and fragment.
    pub path: String,
    /// The query of the target, without its `?`.
    pub query: String,
    /// The value of each `Host` line.
    pub hosts: Vec<String>,
    /// The value of each `Origin` line.
    pub origins: Vec<String>,
    /// The value of the first `X-Compass-Challenge` line.
    pub challenge: Option<String>,
    /// The value of the first `X-Compass-Proof` line.
    pub proof: Option<String>,
    pub keep_alive: bool,
    pub body: Vec<u8>,
}

pub enum Parsed {
    Incomplete,
    /// The status to refuse with; the connection holds no further request.
    Invalid(u16),
    /// The request and the number of bytes it takes, its body included.
    Complete(Request, usize),
}

fn is_name_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&byte)
}

/// Reads the request at the start of `input`.
pub fn parse_request(input: &[u8]) -> Parsed {
    let window = &input[..input.len().min(MAX_HEAD)];
    let Some(head_end) = window.windows(HEAD_END.len()).position(|bytes| bytes == HEAD_END) else {
        return if input.len() >= MAX_HEAD { Parsed::Invalid(431) } else { Parsed::Incomplete };
    };
    let Ok(head) = std::str::from_utf8(&input[..head_end]) else {
        return Parsed::Invalid(400);
    };
    // A bare CR or LF ends a line for some readers, hiding what follows it.
    if head.split("\r\n").any(|line| line.contains(['\r', '\n', '\0'])) {
        return Parsed::Invalid(400);
    }
    let mut lines = head.split("\r\n");
    let mut first = lines.next().unwrap_or("").split(' ');
    let (Some(method), Some(target), Some(version), None) = (first.next(), first.next(), first.next(), first.next())
    else {
        return Parsed::Invalid(400);
    };
    if !matches!(version, "HTTP/1.0" | "HTTP/1.1") {
        return Parsed::Invalid(400);
    }
    let (mut hosts, mut origins) = (Vec::new(), Vec::new());
    let (mut challenge, mut proof) = (None, None);
    let mut length = None;
    let (mut close, mut keep) = (false, false);
    for line in lines {
        let Some((name, value)) = line.split_once(':') else {
            return Parsed::Invalid(400);
        };
        if name.is_empty() || !name.bytes().all(is_name_byte) {
            return Parsed::Invalid(400);
        }
        let value = value.trim_matches([' ', '\t']);
        if name.eq_ignore_ascii_case("host") {
            hosts.push(value.to_string());
        } else if name.eq_ignore_ascii_case("origin") {
            origins.push(value.to_string());
        } else if name.eq_ignore_ascii_case("x-compass-challenge") {
            challenge.get_or_insert_with(|| value.to_string());
        } else if name.eq_ignore_ascii_case("x-compass-proof") {
            proof.get_or_insert_with(|| value.to_string());
        } else if name.eq_ignore_ascii_case("content-length") {
            let digits = !value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit());
            match value.parse::<u64>() {
                Ok(n) if digits && length.is_none_or(|held| held == n) => length = Some(n),
                _ => return Parsed::Invalid(400),
            }
        } else if name.eq_ignore_ascii_case("transfer-encoding") {
            return Parsed::Invalid(501);
        } else if name.eq_ignore_ascii_case("connection") {
            for option in value.split(',').map(|option| option.trim_matches([' ', '\t'])) {
                close |= option.eq_ignore_ascii_case("close");
                keep |= option.eq_ignore_ascii_case("keep-alive");
            }
        }
    }
    let length = match usize::try_from(length.unwrap_or(0)) {
        Ok(length) if length <= MAX_BODY => length,
        _ => return Parsed::Invalid(413),
    };
    let total = head_end + HEAD_END.len() + length;
    if input.len() < total {
        return Parsed::Incomplete;
    }
    // `close` ends the connection wherever it stands (RFC 9112, section 9.3).
    let keep_alive = !close && (keep || version == "HTTP/1.1");
    let target = target.split('#').next().unwrap_or("");
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let request = Request {
        method: method.to_string(),
        path: path.to_string(),
        query: query.to_string(),
        hosts,
        origins,
        challenge,
        proof,
        keep_alive,
        body: input[head_end + HEAD_END.len()..total].to_vec(),
    };
    Parsed::Complete(request, total)
}

/// Appends one answer to `out`, with `headers`, whole lines that each end in
/// CRLF, beside its own. Every answer forbids sending its address on, reading it
/// as another type than it names, and storing it.
pub fn write_response(out: &mut Vec<u8>, status: u16, kind: &str, headers: &str, body: &[u8], keep_alive: bool) {
    let reason = match status {
        200 => "OK",
        204 => "No Content",
        303 => "See Other",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        410 => "Gone",
        413 => "Content Too Large",
        431 => "Request Header Fields Too Large",
        501 => "Not Implemented",
        503 => "Service Unavailable",
        _ => "Internal Server Error",
    };
    let connection = if keep_alive { "keep-alive" } else { "close" };
    // Writing to a `Vec` cannot fail.
    let _ = write!(out, "HTTP/1.1 {status} {reason}\r\n");
    // A 204 has no body and names none.
    if status != 204 {
        let _ = write!(out, "Content-Type: {kind}\r\nContent-Length: {}\r\n", body.len());
    }
    let _ = write!(
        out,
        "{headers}Cache-Control: no-store\r\nReferrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: {connection}\r\n\r\n"
    );
    out.extend_from_slice(body);
}

/// Appends to `out` the head of an event stream, an answer that ends when the
/// connection closes, with `headers` as in `write_response`.
pub fn write_stream_head(out: &mut Vec<u8>, headers: &str) {
    let _ = write!(
        out,
        "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n{headers}Cache-Control: no-store\r\n\
         Referrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n"
    );
}

/// Appends to `out` the head of the event stream of a review's page and the
/// event that opens it.
pub fn write_stream_opening(out: &mut Vec<u8>) {
    write_stream_head(out, "");
    out.extend_from_slice(b"event: hello\ndata: {}\n\n");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refusal(input: &[u8]) -> Option<u16> {
        match parse_request(input) {
            Parsed::Invalid(status) => Some(status),
            _ => None,
        }
    }

    fn request_of_size(size: usize) -> Vec<u8> {
        let start = "GET /ping HTTP/1.1\r\nX-Fill: ";
        let fill = "a".repeat(size - start.len() - HEAD_END.len());
        format!("{start}{fill}\r\n\r\n").into_bytes()
    }

    #[test]
    fn a_head_over_16_kb_gets_431() {
        assert!(matches!(parse_request(&request_of_size(MAX_HEAD)), Parsed::Complete(_, MAX_HEAD)));
        assert_eq!(refusal(&request_of_size(MAX_HEAD + 1)), Some(431));
        assert_eq!(refusal(&request_of_size(MAX_HEAD + 4096)[..MAX_HEAD]), Some(431));
    }

    #[test]
    fn two_different_content_lengths_get_400() {
        let request = b"GET / HTTP/1.1\r\nContent-Length: 5\r\nContent-Length: 4\r\n\r\nhello";
        assert_eq!(refusal(request), Some(400));
    }

    #[test]
    fn transfer_encoding_gets_501() {
        let request = b"GET / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n";
        assert_eq!(refusal(request), Some(501));
    }

    #[test]
    fn two_host_lines_are_both_kept_for_the_403() {
        let request = b"GET / HTTP/1.1\r\nHost: a\r\nhost: b\r\n\r\n";
        assert!(matches!(parse_request(request), Parsed::Complete(r, _) if r.hosts == ["a", "b"]));
    }
}
