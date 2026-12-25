//! Reading HTTP/1.1 requests and writing answers, within fixed limits. A
//! request whose end two readers could place differently is refused.

use std::io::Write;

/// The most bytes of a request head, the blank line that ends it included.
pub const MAX_HEAD: usize = 16 * 1024;

const HEAD_END: &[u8] = b"\r\n\r\n";

#[derive(Default)]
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
    /// The values of the first `Sec-Fetch-Mode` and `Sec-Fetch-Dest` lines.
    pub fetch_mode: Option<String>,
    pub fetch_dest: Option<String>,
    /// The values of the first `If-None-Match`, `If-Range` and `Range` lines.
    pub none_match: Option<String>,
    pub if_range: Option<String>,
    pub range: Option<String>,
    /// The `Content-Length`, None when no line gives it.
    pub length: Option<u64>,
    pub keep_alive: bool,
    /// Empty until the body has arrived whole.
    pub body: Vec<u8>,
}

pub enum Parsed {
    Incomplete,
    /// The status to refuse with; the connection holds no further request.
    Invalid(u16),
    /// The request without its body, and the number of bytes its head takes.
    Complete(Request, usize),
}

fn is_name_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&byte)
}

/// Reads the head of the request at the start of `input`.
pub fn parse_head(input: &[u8]) -> Parsed {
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
    let target = target.split('#').next().unwrap_or("");
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    let mut request = Request { method: method.into(), path: path.into(), query: query.into(), ..Request::default() };
    let (mut close, mut keep) = (false, false);
    for line in lines {
        let Some((name, value)) = line.split_once(':') else {
            return Parsed::Invalid(400);
        };
        if name.is_empty() || !name.bytes().all(is_name_byte) {
            return Parsed::Invalid(400);
        }
        let value = value.trim_matches([' ', '\t']);
        let single = [
            ("x-compass-challenge", &mut request.challenge),
            ("x-compass-proof", &mut request.proof),
            ("sec-fetch-mode", &mut request.fetch_mode),
            ("sec-fetch-dest", &mut request.fetch_dest),
            ("if-none-match", &mut request.none_match),
            ("if-range", &mut request.if_range),
            ("range", &mut request.range),
        ];
        if let Some((_, held)) = single.into_iter().find(|(known, _)| name.eq_ignore_ascii_case(known)) {
            held.get_or_insert_with(|| value.to_string());
        } else if name.eq_ignore_ascii_case("host") {
            request.hosts.push(value.to_string());
        } else if name.eq_ignore_ascii_case("origin") {
            request.origins.push(value.to_string());
        } else if name.eq_ignore_ascii_case("content-length") {
            let digits = !value.is_empty() && value.bytes().all(|byte| byte.is_ascii_digit());
            match value.parse::<u64>() {
                Ok(n) if digits && request.length.is_none_or(|held| held == n) => request.length = Some(n),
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
    // `close` ends the connection wherever it stands (RFC 9112, section 9.3).
    request.keep_alive = !close && (keep || version == "HTTP/1.1");
    Parsed::Complete(request, head_end + HEAD_END.len())
}

/// What stands in the head of an answer beside the lines of every answer.
pub struct Head<'a> {
    pub status: u16,
    /// The value of `Content-Type`; with none, `headers` name one or the answer has none.
    pub kind: &'a str,
    /// The value of `Cache-Control`.
    pub cache: &'a str,
    /// Whole lines that each end in CRLF.
    pub headers: &'a str,
    /// The bytes of the body that follows.
    pub length: u64,
    pub keep_alive: bool,
}

fn reason_of(status: u16) -> &'static str {
    match status {
        200 => "OK",
        204 => "No Content",
        206 => "Partial Content",
        303 => "See Other",
        304 => "Not Modified",
        400 => "Bad Request",
        403 => "Forbidden",
        404 => "Not Found",
        405 => "Method Not Allowed",
        408 => "Request Timeout",
        409 => "Conflict",
        410 => "Gone",
        411 => "Length Required",
        413 => "Content Too Large",
        416 => "Range Not Satisfiable",
        422 => "Unprocessable Content",
        431 => "Request Header Fields Too Large",
        501 => "Not Implemented",
        502 => "Bad Gateway",
        503 => "Service Unavailable",
        _ => "Internal Server Error",
    }
}

/// Appends the head of an answer to `out`. Every answer forbids sending its
/// address on and reading it as another type than it names.
pub fn write_head(out: &mut Vec<u8>, head: &Head) {
    let Head { status, kind, cache, headers, length, keep_alive } = head;
    let connection = if *keep_alive { "keep-alive" } else { "close" };
    // Writing to a `Vec` cannot fail.
    let _ = write!(out, "HTTP/1.1 {status} {}\r\n", reason_of(*status));
    // These two have no body and name none.
    if !matches!(status, 204 | 304) {
        if !kind.is_empty() {
            let _ = write!(out, "Content-Type: {kind}\r\n");
        }
        let _ = write!(out, "Content-Length: {length}\r\n");
    }
    let _ = write!(
        out,
        "{headers}Cache-Control: {cache}\r\nReferrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: {connection}\r\n\r\n"
    );
}

/// Appends to `out` the head of an event stream, an answer that ends when the
/// connection closes, with `headers`, whole lines that each end in CRLF.
pub fn write_stream_head(out: &mut Vec<u8>, headers: &str) {
    let _ = write!(
        out,
        "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n{headers}Cache-Control: no-store\r\n\
         Referrer-Policy: no-referrer\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n"
    );
}

#[cfg(test)]
mod tests {
    use super::*;

    fn refusal(input: &[u8]) -> Option<u16> {
        match parse_head(input) {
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
        assert!(matches!(parse_head(&request_of_size(MAX_HEAD)), Parsed::Complete(_, MAX_HEAD)));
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
        assert!(matches!(parse_head(request), Parsed::Complete(r, _) if r.hosts == ["a", "b"]));
    }

    #[test]
    fn the_lines_a_page_sends_for_a_file_are_read_once_each() {
        let request =
            b"GET /r/a/1/t/files/x.mp4?a=1#b HTTP/1.1\r\nSec-Fetch-Mode: navigate\r\nsec-fetch-dest: iframe\r\n\
            If-None-Match: \"a\"\r\nIF-NONE-MATCH: \"b\"\r\nIf-Range: \"c\"\r\nRange:  bytes=0-1 \r\n\r\n";
        let Parsed::Complete(request, _) = parse_head(request) else {
            panic!("refused");
        };
        assert_eq!((&*request.path, &*request.query), ("/r/a/1/t/files/x.mp4", "a=1"));
        let read = [&request.fetch_mode, &request.fetch_dest, &request.none_match, &request.if_range, &request.range];
        assert_eq!(read.map(|value| value.as_deref().unwrap()), ["navigate", "iframe", "\"a\"", "\"c\"", "bytes=0-1"]);
        assert_eq!(request.length, None);
    }

    #[test]
    fn a_declared_length_is_told_apart_from_none() {
        let read = |line: &str| match parse_head(format!("POST / HTTP/1.1\r\n{line}\r\n").as_bytes()) {
            Parsed::Complete(request, _) => Ok(request.length),
            Parsed::Invalid(status) => Err(status),
            Parsed::Incomplete => Err(0),
        };
        assert_eq!(read(""), Ok(None));
        assert_eq!(read("Content-Length: 0\r\n"), Ok(Some(0)));
        assert_eq!(read("Content-Length: 18446744073709551615\r\n"), Ok(Some(u64::MAX)));
        assert_eq!(read(&format!("Content-Length: {}\r\n", "9".repeat(40))), Err(400));
    }

    #[test]
    fn each_status_an_answer_uses_has_its_own_reason() {
        let known =
            [200, 204, 206, 303, 304, 400, 403, 404, 405, 408, 409, 410, 411, 413, 416, 422, 431, 500, 501, 502, 503];
        let reasons: std::collections::HashSet<_> = known.into_iter().map(reason_of).collect();
        assert_eq!(reasons.len(), known.len());
    }

    #[test]
    fn an_answer_with_no_body_names_no_type_and_no_length() {
        for (status, is_named) in [(200, true), (204, false), (304, false)] {
            let mut out = Vec::new();
            let head =
                Head { status, kind: "a/b", cache: "no-cache", headers: "ETag: x\r\n", length: 3, keep_alive: true };
            write_head(&mut out, &head);
            let text = String::from_utf8(out).unwrap();
            assert_eq!(text.contains("Content-Type: a/b\r\nContent-Length: 3\r\n"), is_named, "{text}");
            assert!(text.contains("\r\nETag: x\r\nCache-Control: no-cache\r\n") && !text.contains("no-store"));
        }
    }
}
