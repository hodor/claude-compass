//! Python's `str` and the values its `json` module reads.
//!
//! A Python string can hold a surrogate with no partner, which Rust's cannot.
//! A string is held as a `String` in which `NUL` starts a pair: `NUL NUL` is
//! `NUL`, and `NUL` with the character `MARK + n` is the surrogate
//! `U+D800 + n`. The marks have no case and are not spaces, so a string is
//! stripped, split and lowercased as it stands.

use std::collections::HashMap;
use std::ffi::{OsStr, OsString};
use std::fmt::Write;

const MARK: u32 = 0x4E00;
/// The most digits Python's `int` reads.
const MAX_DIGITS: usize = 4300;

/// Appends the code point `code`.
fn push_code(out: &mut String, code: u32) {
    match code {
        0 => out.push_str("\0\0"),
        0xD800..=0xDFFF => {
            out.push('\0');
            out.extend(char::from_u32(MARK + code - 0xD800));
        }
        _ => out.push(char::from_u32(code).unwrap_or('\u{fffd}')),
    }
}

/// The code points of `text`.
pub fn codes(text: &str) -> impl Iterator<Item = u32> {
    let mut chars = text.chars();
    std::iter::from_fn(move || match chars.next()? {
        '\0' => Some(chars.next().filter(|&mark| mark != '\0').map_or(0, |mark| u32::from(mark) - MARK + 0xD800)),
        c => Some(u32::from(c)),
    })
}

/// `text`, which holds no surrogate, as a held string.
pub fn hold(text: String) -> String {
    if text.contains('\0') { text.replace('\0', "\0\0") } else { text }
}

/// The name the file system gives, as Python decodes it.
#[cfg(windows)]
pub fn from_os(name: &OsStr) -> String {
    use std::os::windows::ffi::OsStrExt;

    let mut out = String::with_capacity(name.len());
    for unit in char::decode_utf16(name.encode_wide()) {
        push_code(&mut out, unit.map_or_else(|lone| u32::from(lone.unpaired_surrogate()), u32::from));
    }
    out
}

/// `text` as the file system takes it.
#[cfg(windows)]
pub fn to_os(text: &str) -> OsString {
    use std::os::windows::ffi::OsStringExt;

    let mut units = Vec::with_capacity(text.len());
    for code in codes(text) {
        match char::from_u32(code) {
            Some(c) => units.extend_from_slice(c.encode_utf16(&mut [0; 2])),
            None => units.push(code as u16),
        }
    }
    OsString::from_wide(&units)
}

/// The name the file system gives, as Python decodes it: a byte that is not
/// UTF-8 is the surrogate `U+DC00` plus the byte.
#[cfg(not(windows))]
pub fn from_os(name: &OsStr) -> String {
    use std::os::unix::ffi::OsStrExt;

    let mut out = String::with_capacity(name.len());
    for chunk in name.as_bytes().utf8_chunks() {
        out.push_str(chunk.valid());
        for &byte in chunk.invalid() {
            push_code(&mut out, 0xDC00 + u32::from(byte));
        }
    }
    out
}

/// `text` as the file system takes it.
#[cfg(not(windows))]
pub fn to_os(text: &str) -> OsString {
    use std::os::unix::ffi::OsStringExt;

    let mut bytes = Vec::with_capacity(text.len());
    for code in codes(text) {
        match code {
            0xDC80..=0xDCFF => bytes.push(code as u8),
            _ => {
                let c = char::from_u32(code).unwrap_or('\u{fffd}');
                bytes.extend_from_slice(c.encode_utf8(&mut [0; 4]).as_bytes());
            }
        }
    }
    OsString::from_vec(bytes)
}

/// Appends `text` as a JSON string.
pub fn write_string(out: &mut String, text: &str) {
    out.push('"');
    for code in codes(text) {
        match char::from_u32(code) {
            Some(c @ ('"' | '\\')) => out.extend(['\\', c]),
            Some(c) if c >= ' ' => out.push(c),
            // Writing into a `String` cannot fail.
            _ => _ = write!(out, "\\u{code:04x}"),
        }
    }
    out.push('"');
}

/// A value as `json.loads` reads it, nested to any depth: no operation on one
/// recurses.
pub enum Value {
    Null,
    Bool(bool),
    /// The decimal digits, with a `-` for a negative number.
    Int(Box<str>),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Dict(HashMap<String, Value>),
}

impl Value {
    /// The member `key` of an object.
    pub fn get(&self, key: &str) -> Option<&Value> {
        match self {
            Value::Dict(members) => members.get(key),
            _ => None,
        }
    }

    /// Removes the member `key` of an object and returns it.
    pub fn take(&mut self, key: &str) -> Option<Value> {
        match self {
            Value::Dict(members) => members.remove(key),
            _ => None,
        }
    }

    /// Moves the values a container holds into `held`.
    fn empty_into(&mut self, held: &mut Vec<Value>) {
        match self {
            Value::List(items) => held.append(items),
            Value::Dict(members) => held.extend(members.drain().map(|(_, value)| value)),
            _ => {}
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(text) => Some(text),
            _ => None,
        }
    }

    pub fn as_list(&self) -> Option<&[Value]> {
        match self {
            Value::List(items) => Some(items),
            _ => None,
        }
    }

    pub fn is_int(&self) -> bool {
        matches!(self, Value::Int(_))
    }

    /// An integer that can name a position.
    pub fn as_position(&self) -> Option<usize> {
        match self {
            Value::Int(digits) => digits.parse().ok(),
            _ => None,
        }
    }

    /// The digits of a number that is whole, as `==` compares it with another.
    fn whole(&self) -> Option<String> {
        match self {
            Value::Bool(value) => Some(u8::from(*value).to_string()),
            Value::Int(digits) => Some(digits.to_string()),
            // Adding zero turns `-0.0` into `0.0`.
            Value::Float(value) if value.is_finite() && value.fract() == 0.0 => Some(format!("{:.0}", value + 0.0)),
            _ => None,
        }
    }

    /// Python's `==`.
    pub fn equals(&self, other: &Value) -> bool {
        let mut pairs = vec![(self, other)];
        while let Some(pair) = pairs.pop() {
            let same = match pair {
                (Value::Null, Value::Null) => true,
                (Value::Str(a), Value::Str(b)) => a == b,
                (Value::List(a), Value::List(b)) => {
                    pairs.extend(a.iter().zip(b));
                    a.len() == b.len()
                }
                (Value::Dict(a), Value::Dict(b)) => {
                    a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).map(|b| pairs.push((a, b))).is_some())
                }
                (Value::Float(a), Value::Float(b)) => a == b,
                (a, b) => a.whole().is_some_and(|a| b.whole() == Some(a)),
            };
            if !same {
                return false;
            }
        }
        true
    }
}

impl Drop for Value {
    fn drop(&mut self) {
        let mut held = Vec::new();
        self.empty_into(&mut held);
        while let Some(mut value) = held.pop() {
            value.empty_into(&mut held);
        }
    }
}

/// An array or object that is still being read, with the key of the member
/// that comes next.
enum Open {
    List(Vec<Value>),
    Dict(HashMap<String, Value>, String),
}

struct Reader<'a> {
    text: &'a str,
    at: usize,
}

impl Reader<'_> {
    fn peek(&self) -> u8 {
        self.text.as_bytes().get(self.at).copied().unwrap_or(0)
    }

    fn take(&mut self, byte: u8) -> bool {
        let found = self.peek() == byte;
        self.at += usize::from(found);
        found
    }

    fn skip_space(&mut self) {
        while matches!(self.peek(), b' ' | b'\t' | b'\n' | b'\r') {
            self.at += 1;
        }
    }

    fn skip_digits(&mut self) -> bool {
        let from = self.at;
        while self.peek().is_ascii_digit() {
            self.at += 1;
        }
        self.at > from
    }

    fn hex(&mut self) -> Option<u32> {
        let digits = self.text.get(self.at..self.at + 4).filter(|d| d.bytes().all(|b| b.is_ascii_hexdigit()))?;
        self.at += 4;
        u32::from_str_radix(digits, 16).ok()
    }

    /// The string whose opening quote has been read.
    fn string(&mut self) -> Option<String> {
        let mut out = String::new();
        let mut from = self.at;
        loop {
            match self.peek() {
                b'"' => break,
                b'\\' => {}
                0..0x20 => return None,
                _ => {
                    self.at += 1;
                    continue;
                }
            }
            out.push_str(&self.text[from..self.at]);
            self.at += 1;
            let escape = self.peek();
            self.at += 1;
            let code = match escape {
                b'"' | b'\\' | b'/' => u32::from(escape),
                b'b' => 8,
                b'f' => 12,
                b'n' => 10,
                b'r' => 13,
                b't' => 9,
                b'u' => {
                    let mut code = self.hex()?;
                    if (0xD800..0xDC00).contains(&code) && self.text[self.at..].starts_with("\\u") {
                        let single = self.at;
                        self.at += 2;
                        let low = self.hex()?;
                        if (0xDC00..0xE000).contains(&low) {
                            code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                        } else {
                            self.at = single;
                        }
                    }
                    code
                }
                _ => return None,
            };
            push_code(&mut out, code);
            from = self.at;
        }
        out.push_str(&self.text[from..self.at]);
        self.at += 1;
        Some(out)
    }

    /// The key of the next member, and the colon after it.
    fn key(&mut self) -> Option<String> {
        self.skip_space();
        if !self.take(b'"') {
            return None;
        }
        let key = self.string()?;
        self.skip_space();
        self.take(b':').then_some(key)
    }

    fn number(&mut self) -> Option<Value> {
        let from = self.at;
        self.take(b'-');
        if !self.take(b'0') && !self.skip_digits() {
            return None;
        }
        let whole = self.at;
        if self.take(b'.') && !self.skip_digits() {
            self.at = whole;
        }
        let fraction = self.at;
        if self.take(b'e') || self.take(b'E') {
            let _ = self.take(b'+') || self.take(b'-');
            if !self.skip_digits() {
                self.at = fraction;
            }
        }
        let number = &self.text[from..self.at];
        if self.at > whole {
            return number.parse().ok().map(Value::Float);
        }
        let digits = number.strip_prefix('-').unwrap_or(number);
        if digits.len() > MAX_DIGITS {
            return None;
        }
        Some(Value::Int(if digits == "0" { digits } else { number }.into()))
    }

    /// A value that is no container.
    fn scalar(&mut self) -> Option<Value> {
        if self.take(b'"') {
            return self.string().map(Value::Str);
        }
        let words = [
            ("null", Value::Null),
            ("true", Value::Bool(true)),
            ("false", Value::Bool(false)),
            ("NaN", Value::Float(f64::NAN)),
            ("Infinity", Value::Float(f64::INFINITY)),
            ("-Infinity", Value::Float(f64::NEG_INFINITY)),
        ];
        let rest = &self.text[self.at..];
        match words.into_iter().find(|(word, _)| rest.starts_with(word)) {
            Some((word, value)) => {
                self.at += word.len();
                Some(value)
            }
            None => self.number(),
        }
    }
}

/// The value `json.loads(text)` gives, None where it raises `ValueError`.
pub fn loads(text: &str) -> Option<Value> {
    let mut reader = Reader { text, at: 0 };
    let mut open = Vec::new();
    loop {
        reader.skip_space();
        let mut value = if reader.take(b'[') {
            reader.skip_space();
            if !reader.take(b']') {
                open.push(Open::List(Vec::new()));
                continue;
            }
            Value::List(Vec::new())
        } else if reader.take(b'{') {
            reader.skip_space();
            if !reader.take(b'}') {
                open.push(Open::Dict(HashMap::new(), reader.key()?));
                continue;
            }
            Value::Dict(HashMap::new())
        } else {
            reader.scalar()?
        };
        // Puts the value into the container that holds it, and each container it ends into its own.
        loop {
            reader.skip_space();
            match open.last_mut() {
                None => return (reader.at == text.len()).then_some(value),
                Some(Open::List(items)) => {
                    items.push(value);
                    if reader.take(b',') {
                        break;
                    }
                    if !reader.take(b']') {
                        return None;
                    }
                }
                Some(Open::Dict(members, key)) => {
                    members.insert(std::mem::take(key), value);
                    if reader.take(b',') {
                        *key = reader.key()?;
                        break;
                    }
                    if !reader.take(b'}') {
                        return None;
                    }
                }
            }
            value = match open.pop()? {
                Open::List(items) => Value::List(items),
                Open::Dict(members, _) => Value::Dict(members),
            };
        }
    }
}
