//! Python's `str` and the values its `json` module reads and writes.
//!
//! A Python string can hold a surrogate with no partner, which Rust's cannot.
//! A string is held as a `String` in which `NUL` starts a pair: `NUL NUL` is
//! `NUL`, and `NUL` with the character `MARK + n` is the surrogate
//! `U+D800 + n`. The marks have no case and are not spaces, so a string is
//! stripped, split and lowercased as it stands.

use std::collections::HashMap;
use std::ffi::{OsStr, OsString};
use std::fmt::Write;

use crate::order;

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

/// Appends `text` as a JSON string, its characters outside ASCII as they are
/// and a lone surrogate escaped.
pub fn write_string(out: &mut String, text: &str) {
    write_escaped(out, text, false);
}

/// Appends `text` as the JSON string Python writes, with `ascii` every character
/// but those from the space to `~` escaped.
fn write_escaped(out: &mut String, text: &str, ascii: bool) {
    out.push('"');
    for code in codes(text) {
        match char::from_u32(code) {
            Some(c @ ('"' | '\\')) => out.extend(['\\', c]),
            Some('\n') => out.push_str("\\n"),
            Some('\r') => out.push_str("\\r"),
            Some('\t') => out.push_str("\\t"),
            Some('\u{8}') => out.push_str("\\b"),
            Some('\u{c}') => out.push_str("\\f"),
            Some(c) if c >= ' ' && (!ascii || c <= '~') => out.push(c),
            Some(c) => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    // Writing into a `String` cannot fail.
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
            None => _ = write!(out, "\\u{code:04x}"),
        }
    }
    out.push('"');
}

/// The most digits after the first that the exact value of a float has.
const MOST_DIGITS: usize = 766;

/// The shortest digits that read back as `value`, a finite number, in the form
/// `d.ddde<power>`. Of two that are equally near it, those that end in an even
/// digit.
fn find_shortest(value: f64) -> String {
    let found = format!("{value:e}");
    let (digits, power) = found.split_once('e').unwrap_or((&found, "0"));
    let count = digits.bytes().filter(u8::is_ascii_digit).count();
    let last = digits.as_bytes()[digits.len() - 1];
    // The value is halfway between two when one digit more, a 5, is exact.
    let halves = |places: usize| {
        let exact = format!("{value:.places$e}");
        let exact = exact.split('e').next().unwrap_or_default().trim_end_matches('0');
        (exact.ends_with('5') && exact.bytes().filter(u8::is_ascii_digit).count() == count + 1)
            .then(|| exact.to_string())
    };
    if last % 2 == 0 || halves(count).is_none() {
        return found;
    }
    let Some(exact) = halves(MOST_DIGITS) else {
        return found;
    };
    let is_below = exact.starts_with(digits);
    let other = if is_below { last + 1 } else { last - 1 };
    let other = format!("{}{}e{power}", &digits[..digits.len() - 1], char::from(other));
    if other.parse() == Ok(value) { other } else { found }
}

/// The digits of `spelled`, of the form `d.ddde<power>` with a power from -4 to
/// 15, as a number with a point and no power.
fn spell_plain(spelled: &str, power: i32) -> String {
    let digits = spelled.split('e').next().unwrap_or_default();
    let (sign, digits) = digits.strip_prefix('-').map_or(("", digits), |digits| ("-", digits));
    let digits = digits.replace('.', "");
    let before = usize::try_from(power + 1).unwrap_or(0);
    if before == 0 {
        return format!("{sign}0.{}{digits}", "0".repeat(power.unsigned_abs() as usize - 1));
    }
    if digits.len() <= before {
        return format!("{sign}{digits:0<before$}.0");
    }
    format!("{sign}{}.{}", &digits[..before], &digits[before..])
}

/// Appends `value` as Python's `repr` writes a float, in the shortest digits
/// that read back as it, and as its `json` module names the three others.
fn write_float(out: &mut String, value: f64) {
    if value.is_nan() {
        return out.push_str("NaN");
    }
    if value.is_infinite() {
        return out.push_str(if value > 0.0 { "Infinity" } else { "-Infinity" });
    }
    let exponent = find_shortest(value);
    let power: i32 = exponent.split_once('e').and_then(|(_, power)| power.parse().ok()).unwrap_or(0);
    let _ = if value == 0.0 || (-4..16).contains(&power) {
        write!(out, "{}", spell_plain(&exponent, power))
    } else {
        let digits = exponent.split('e').next().unwrap_or_default();
        write!(out, "{digits}e{}{:02}", if power < 0 { '-' } else { '+' }, power.abs())
    };
}

/// The members of an object, in the order they were first set.
#[derive(Default)]
pub struct Members {
    list: Vec<(String, Value)>,
    /// The place of each key in `list`, once there are more than `FEW`.
    places: Option<Box<HashMap<String, usize>>>,
}

/// The most members an object is searched through without an index.
const FEW: usize = 16;

impl Members {
    fn find(&self, key: &str) -> Option<usize> {
        match &self.places {
            Some(places) => places.get(key).copied(),
            None => self.list.iter().position(|(held, _)| held == key),
        }
    }

    /// Writes the index anew.
    fn index(&mut self) {
        let places = || self.list.iter().enumerate().map(|(at, (key, _))| (key.clone(), at)).collect();
        self.places = (self.list.len() > FEW).then(|| Box::new(places()));
    }

    pub fn len(&self) -> usize {
        self.list.len()
    }

    pub fn is_empty(&self) -> bool {
        self.list.is_empty()
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.find(key).map(|at| &self.list[at].1)
    }

    pub fn get_mut(&mut self, key: &str) -> Option<&mut Value> {
        self.find(key).map(|at| &mut self.list[at].1)
    }

    /// Sets the member `key`: one that is held keeps its place.
    pub fn insert(&mut self, key: String, value: Value) {
        if let Some(at) = self.find(&key) {
            self.list[at].1 = value;
            return;
        }
        if let Some(places) = &mut self.places {
            places.insert(key.clone(), self.list.len());
        }
        self.list.push((key, value));
        if self.places.is_none() && self.list.len() > FEW {
            self.index();
        }
    }

    /// Takes out the member `key`; those after it move up.
    pub fn remove(&mut self, key: &str) -> Option<Value> {
        let at = self.find(key)?;
        let (_, value) = self.list.remove(at);
        self.index();
        Some(value)
    }

    /// Takes out all members.
    pub fn take(&mut self) -> Vec<(String, Value)> {
        self.places = None;
        std::mem::take(&mut self.list)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&String, &Value)> {
        self.list.iter().map(|(key, value)| (key, value))
    }
}

/// The three forms in which Python's `json.dumps` is asked for JSON.
#[derive(Clone, Copy, PartialEq)]
pub enum Form {
    /// `indent=2, ensure_ascii=False`
    Indented,
    /// No argument.
    Line,
    /// `sort_keys=True`
    Sorted,
}

/// A container that is being written, with those of its values still to write.
enum Rest<'a> {
    List(std::slice::Iter<'a, Value>),
    Dict(std::vec::IntoIter<(&'a String, &'a Value)>),
}

/// `value` in `form`, None for one the form cannot hold: a lone surrogate in
/// `Indented`, whose text is written to a file as UTF-8.
pub fn dumps(value: &Value, form: Form) -> Option<String> {
    let is_indented = form == Form::Indented;
    let mut out = String::new();
    let mut open: Vec<Rest<'_>> = Vec::new();
    let mut next = Some(value);
    let write_text = |out: &mut String, text: &str| {
        let is_whole = !is_indented || codes(text).all(|code| char::from_u32(code).is_some());
        write_escaped(out, text, !is_indented);
        is_whole
    };
    let start_line = |out: &mut String, depth: usize| {
        if is_indented {
            out.push('\n');
            out.extend(std::iter::repeat_n("  ", depth));
        }
    };
    loop {
        // Writes `next`, then the end of every container it ends.
        if let Some(value) = next.take() {
            match value {
                Value::Null => out.push_str("null"),
                Value::Bool(value) => out.push_str(if *value { "true" } else { "false" }),
                Value::Int(digits) => out.push_str(digits),
                Value::Float(value) => write_float(&mut out, *value),
                Value::Str(text) => {
                    if !write_text(&mut out, text) {
                        return None;
                    }
                }
                Value::List(items) if items.is_empty() => out.push_str("[]"),
                Value::Dict(members) if members.is_empty() => out.push_str("{}"),
                Value::List(items) => {
                    out.push('[');
                    open.push(Rest::List(items.iter()));
                }
                Value::Dict(members) => {
                    out.push('{');
                    let mut listed: Vec<_> = members.iter().collect();
                    if form == Form::Sorted {
                        order::sort_by(&mut listed, |(a, _), (b, _)| codes(a).cmp(codes(b)));
                    }
                    open.push(Rest::Dict(listed.into_iter()));
                }
            }
        }
        let depth = open.len();
        let Some(rest) = open.last_mut() else {
            return Some(out);
        };
        let is_first = out.ends_with(if matches!(rest, Rest::List(_)) { '[' } else { '{' });
        let (key, value, end) = match rest {
            Rest::List(items) => (None, items.next(), ']'),
            Rest::Dict(members) => {
                let (key, value) = members.next().unzip();
                (key, value, '}')
            }
        };
        if value.is_none() {
            open.pop();
            start_line(&mut out, depth - 1);
            out.push(end);
            continue;
        }
        if !is_first {
            out.push_str(if is_indented { "," } else { ", " });
        }
        start_line(&mut out, depth);
        if let Some(key) = key {
            if !write_text(&mut out, key) {
                return None;
            }
            out.push_str(": ");
        }
        next = value;
    }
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
    Dict(Members),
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
            Value::Dict(members) => held.extend(members.list.drain(..).map(|(_, value)| value)),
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
    Dict(Members, String),
}

struct Reader<'a> {
    text: &'a str,
    at: usize,
    /// Whether `NaN` and `Infinity` are no values.
    is_strict: bool,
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
        // The first three are those of JSON itself.
        let known = if self.is_strict { 3 } else { words.len() };
        match words.into_iter().take(known).find(|(word, _)| rest.starts_with(word)) {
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
    read(Reader { text, at: 0, is_strict: false })
}

/// `loads` of the body of a request, which holds no `NaN` and no `Infinity`.
pub fn loads_strict(text: &str) -> Option<Value> {
    read(Reader { text, at: 0, is_strict: true })
}

fn read(mut reader: Reader<'_>) -> Option<Value> {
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
                open.push(Open::Dict(Members::default(), reader.key()?));
                continue;
            }
            Value::Dict(Members::default())
        } else {
            reader.scalar()?
        };
        // Puts the value into the container that holds it, and each container it ends into its own.
        loop {
            reader.skip_space();
            match open.last_mut() {
                None => return (reader.at == reader.text.len()).then_some(value),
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

#[cfg(test)]
mod tests {
    use super::*;

    fn rewrite(text: &str, form: Form) -> Option<String> {
        dumps(&loads(text).unwrap(), form)
    }

    #[test]
    fn an_object_of_many_members_keeps_their_order_and_finds_each_after_a_removal() {
        let mut members = Members::default();
        for number in 0..40 {
            members.insert(format!("k{}", 40 - number), Value::Int(number.to_string().into()));
        }
        members.insert("k40".into(), Value::Null);
        assert!(members.remove("k30").is_some() && members.remove("k30").is_none());
        members.insert("k30".into(), Value::Bool(true));
        let keys: Vec<&str> = members.iter().map(|(key, _)| key.as_str()).collect();
        assert_eq!((keys[0], keys[10], keys[39], keys.len()), ("k40", "k29", "k30", 40));
        assert!(matches!(members.get("k40"), Some(Value::Null)) && matches!(members.get("k30"), Some(Value::Bool(_))));
        assert_eq!(members.get("k1").and_then(Value::as_position), Some(39));
        while !members.is_empty() {
            let key = members.iter().next().map(|(key, _)| key.clone()).unwrap();
            assert!(members.remove(&key).is_some(), "{key}");
        }
    }

    #[test]
    fn a_value_nested_100000_deep_is_written_and_dropped() {
        let text = "[".repeat(100_000) + &"]".repeat(100_000);
        assert_eq!(rewrite(&text, Form::Line), Some(text));
    }

    #[test]
    fn a_body_with_a_constant_is_no_json() {
        for text in ["NaN", "[Infinity]", r#"{"a": -Infinity}"#] {
            assert!(loads(text).is_some() && loads_strict(text).is_none(), "{text}");
        }
        assert!(loads_strict(r#"[null, true, false, -1.5]"#).is_some());
    }

    #[test]
    fn a_float_halfway_between_two_spellings_ends_in_an_even_digit() {
        for (value, spelled) in [
            (1310290096667983.25, "1310290096667983.2"),
            (1310290096667983.75, "1310290096667983.8"),
            (-914047557519374.25, "-914047557519374.2"),
            (70497925612752.625, "70497925612752.62"),
            (4503599627370495.5, "4503599627370495.5"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (123.0, "123.0"),
            (1e15, "1000000000000000.0"),
            (1e16, "1e+16"),
            (-0.0, "-0.0"),
            (5e-324, "5e-324"),
            (f64::MAX, "1.7976931348623157e+308"),
        ] {
            let mut out = String::new();
            write_float(&mut out, value);
            assert_eq!(out, spelled);
        }
    }

    #[test]
    fn a_lone_surrogate_has_no_indented_form() {
        assert_eq!(rewrite(r#"["\udc00"]"#, Form::Indented), None);
        assert_eq!(rewrite(r#"{"\udc00": 1}"#, Form::Indented), None);
        assert_eq!(rewrite(r#"["\udc00"]"#, Form::Line).as_deref(), Some(r#"["\udc00"]"#));
    }
}
