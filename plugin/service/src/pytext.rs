//! Text read as Python reads it: `html.unescape`, `datetime.fromisoformat`,
//! the `int` of a run of `\d` digits and the `\w` of a pattern.

use crate::alnum::ALNUM;
use crate::entities::NAMED;
use crate::pyvalue::codes;

/// What the numeric references `&#128;` to `&#159;` stand for: the characters
/// windows-1252 has at those bytes, and the control character where it has none.
const WINDOWS_1252: [char; 32] = [
    '\u{20ac}', '\u{81}', '\u{201a}', '\u{192}', '\u{201e}', '\u{2026}', '\u{2020}', '\u{2021}', '\u{2c6}', '\u{2030}',
    '\u{160}', '\u{2039}', '\u{152}', '\u{8d}', '\u{17d}', '\u{8f}', '\u{90}', '\u{2018}', '\u{2019}', '\u{201c}',
    '\u{201d}', '\u{2022}', '\u{2013}', '\u{2014}', '\u{2dc}', '\u{2122}', '\u{161}', '\u{203a}', '\u{153}', '\u{9d}',
    '\u{17e}', '\u{178}',
];

/// The zero of each run of ten decimal digits of Unicode 15.1.0, in order.
const DIGIT_ZEROS: [u32; 68] = [
    0x30, 0x660, 0x6f0, 0x7c0, 0x966, 0x9e6, 0xa66, 0xae6, 0xb66, 0xbe6, 0xc66, 0xce6, 0xd66, 0xde6, 0xe50, 0xed0,
    0xf20, 0x1040, 0x1090, 0x17e0, 0x1810, 0x1946, 0x19d0, 0x1a80, 0x1a90, 0x1b50, 0x1bb0, 0x1c40, 0x1c50, 0xa620,
    0xa8d0, 0xa900, 0xa9d0, 0xa9f0, 0xaa50, 0xabf0, 0xff10, 0x104a0, 0x10d30, 0x11066, 0x110f0, 0x11136, 0x111d0,
    0x112f0, 0x11450, 0x114d0, 0x11650, 0x116c0, 0x11730, 0x118e0, 0x11950, 0x11c50, 0x11d50, 0x11da0, 0x11f50,
    0x16a60, 0x16ac0, 0x16b50, 0x1d7ce, 0x1d7d8, 0x1d7e2, 0x1d7ec, 0x1d7f6, 0x1e140, 0x1e2f0, 0x1e4f0, 0x1e950,
    0x1fbf0,
];

/// Whether `c` is a word character of Python's `re`: `_`, or one that
/// `str.isalnum` takes.
pub fn is_word(c: char) -> bool {
    let code = u32::from(c);
    let runs = ALNUM.partition_point(|&(first, _)| first <= code);
    c == '_' || ALNUM[..runs].last().is_some_and(|&(_, last)| code <= last)
}

/// The number a run of decimal digits of any script writes, as its length and
/// its digits with no leading zero, so that two compare as their numbers do.
/// None when `text` is no such run.
pub fn read_number(text: &str) -> Option<(usize, String)> {
    let mut digits = String::new();
    for c in text.chars() {
        let code = u32::from(c);
        let zero = DIGIT_ZEROS[..DIGIT_ZEROS.partition_point(|&zero| zero <= code)].last()?;
        let value = char::from_digit(code - zero, 10)?;
        if value != '0' || !digits.is_empty() {
            digits.push(value);
        }
    }
    (!text.is_empty()).then_some((digits.len(), digits))
}

/// `text` with its character references decoded as Python's `html.unescape`
/// does.
pub fn unescape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(at) = rest.find('&') {
        out.push_str(&rest[..at]);
        rest = &rest[at + 1..];
        match decode_reference(rest, &mut out) {
            Some(used) => rest = &rest[used..],
            None => out.push('&'),
        }
    }
    out.push_str(rest);
    out
}

/// Writes into `out` what the reference at the start of `text`, the part after
/// its `&`, stands for, and returns how much of `text` it takes; None when
/// `text` starts no reference.
fn decode_reference(text: &str, out: &mut String) -> Option<usize> {
    let semicolon = |used: usize| used + usize::from(text[used..].starts_with(';'));
    if let Some(number) = text.strip_prefix('#') {
        let (radix, digits) = match number.strip_prefix(['x', 'X']) {
            Some(hex) => (16, hex),
            None => (10, number),
        };
        let length = digits.chars().take_while(|c| c.is_digit(radix)).count();
        if length == 0 {
            return None;
        }
        let code = digits[..length]
            .chars()
            .try_fold(0_u32, |code, c| code.checked_mul(radix)?.checked_add(c.to_digit(radix)?));
        push_numbered(code.unwrap_or(u32::MAX), out);
        return Some(semicolon(text.len() - digits.len() + length));
    }
    let length: usize = text
        .chars()
        .take(32)
        .take_while(|c| !matches!(c, '\t' | '\n' | '\u{c}' | ' ' | '<' | '&' | '#' | ';'))
        .map(char::len_utf8)
        .sum();
    if length == 0 {
        return None;
    }
    // The longest name of the table that the reference starts with.
    let written = &text[..semicolon(length)];
    let mut fields = NAMED.split_terminator('\0');
    let mut found: Option<(&str, &str)> = None;
    while let (Some(name), Some(value)) = (fields.next(), fields.next()) {
        if written.starts_with(name) && found.is_none_or(|(held, _)| name.len() > held.len()) {
            found = Some((name, value));
        }
    }
    let (name, value) = found?;
    out.push_str(value);
    Some(name.len())
}

/// Writes what the numeric reference to `code` stands for: the replacement
/// character for zero, a surrogate and a number past Unicode; the windows-1252
/// character for `0x80` to `0x9F`; nothing for a noncharacter or one of the
/// other control characters HTML rules out; else the character itself.
fn push_numbered(code: u32, out: &mut String) {
    let c = match code {
        0 => Some('\u{fffd}'),
        0xD => Some('\r'),
        0x80..=0x9F => Some(WINDOWS_1252[(code - 0x80) as usize]),
        0x1..=0x8 | 0xB | 0xE..=0x1F | 0x7F | 0xFDD0..=0xFDEF => None,
        _ if code <= 0x10_FFFF && code & 0xFFFE == 0xFFFE => None,
        _ => Some(char::from_u32(code).unwrap_or('\u{fffd}')),
    };
    out.extend(c);
}

/// Seconds since the epoch of a time that Python's `datetime.fromisoformat`
/// reads with a zone, else None.
pub fn parse_iso(text: &str) -> Option<f64> {
    parse_time(text).filter(|(_, is_zoned)| *is_zoned).map(|(time, _)| time)
}

/// The time that Python's `datetime.fromisoformat` reads, in seconds since the
/// epoch, and whether it names a zone; one that names none is taken as UTC.
pub fn parse_time(text: &str) -> Option<(f64, bool)> {
    // A surrogate is read only as the separator after `YYYY-MM-DD`.
    let text: String = codes(text)
        .enumerate()
        .map(|(at, code)| if at == 10 && (0xD800..0xE000).contains(&code) { Some('T') } else { char::from_u32(code) })
        .collect::<Option<_>>()?;
    let bytes = text.as_bytes();
    let split = find_separator(bytes)?;
    let days = parse_date(bytes, split)?;
    let day = (days * 86_400) as f64;
    if bytes.len() == split {
        return Some((day, false));
    }
    // The separator is any one character.
    let start = split
        + match *bytes.get(split)? {
            0..0x80 => 1,
            0xE0..0xF0 => 3,
            0xF0.. => 4,
            _ => 2,
        };
    let zone = bytes.get(start..)?.iter().position(|b| matches!(b, b'Z' | b'+' | b'-')).map(|at| start + at);
    let ([hour, minute, second], micro, goes_on) = parse_clock(bytes, start, zone.unwrap_or(bytes.len()))?;
    if hour >= 24 || minute >= 60 || second >= 60 {
        return None;
    }
    let time = day + f64::from(hour * 3600 + minute * 60 + second) + f64::from(micro) / 1e6;
    let Some(zone) = zone else {
        return (!goes_on).then_some((time, false));
    };
    let offset = if bytes[zone] == b'Z' {
        if byte_at(bytes, zone + 1) != 0 {
            return None;
        }
        0.0
    } else {
        let ([hours, minutes, seconds], fraction, left) = parse_clock(bytes, zone + 1, bytes.len())?;
        if left {
            return None;
        }
        let whole = hours * 3600 + minutes * 60 + seconds;
        // An offset of zero whole seconds is UTC, whatever its fraction.
        let offset = if whole == 0 { 0.0 } else { f64::from(whole) + f64::from(fraction) / 1e6 };
        if offset >= 86_400.0 {
            return None;
        }
        if bytes[zone] == b'-' { -offset } else { offset }
    };
    Some((time - offset, true))
}

/// The byte at `at`, 0 past the end.
fn byte_at(text: &[u8], at: usize) -> u8 {
    text.get(at).copied().unwrap_or(0)
}

/// The number that the `count` digits at `at` write.
fn parse_digits(text: &[u8], at: usize, count: usize) -> Option<u32> {
    (at..at + count).try_fold(0, |number, i| {
        let byte = byte_at(text, i);
        byte.is_ascii_digit().then(|| number * 10 + u32::from(byte - b'0'))
    })
}

/// Where the date of an ISO time ends, by the forms a date has: `YYYY-MM-DD`,
/// `YYYYMMDD`, `YYYY-Www[-D]` and `YYYYWww[D]`.
fn find_separator(text: &[u8]) -> Option<usize> {
    let digit = |at: usize| byte_at(text, at).is_ascii_digit();
    let length = text.len();
    let end = match (byte_at(text, 4), byte_at(text, 5)) {
        _ if length == 7 => 7,
        (b'-', b'W') if length < 8 => return None,
        (b'-', b'W') if length > 8 && byte_at(text, 8) == b'-' => match length {
            9 => return None,
            // `YYYY-Www-##` is a week, a separator and the hour.
            _ if length > 10 && digit(10) => 8,
            _ => 10,
        },
        (b'-', b'W') => 8,
        (b'-', _) => 10,
        (b'W', _) => {
            let end = (7..length).find(|&at| !digit(at)).unwrap_or(length.max(7));
            match end {
                ..9 => end,
                _ if end % 2 == 0 => 7,
                _ => 8,
            }
        }
        _ => 8,
    };
    Some(end)
}

/// Days from 1970-01-01 of the date that ends at `split`.
fn parse_date(text: &[u8], split: usize) -> Option<i64> {
    let year = i64::from(parse_digits(text, 0, 4)?);
    let dashed = byte_at(text, 4) == b'-';
    let dash = usize::from(dashed);
    let mut at = 4 + dash;
    if year < 1 {
        return None;
    }
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    if byte_at(text, at) == b'W' {
        let week = i64::from(parse_digits(text, at + 1, 2)?);
        at += 3;
        let day = if at < split {
            if dashed && byte_at(text, at) != b'-' {
                return None;
            }
            i64::from(parse_digits(text, at + dash, 1)?)
        } else {
            1
        };
        let first = count_days(year, 1, 1);
        // 0 is Monday; 1970-01-01 is a Thursday.
        let weekday = (first + 3).rem_euclid(7);
        let long = week == 53 && (weekday == 3 || (weekday == 2 && leap));
        if !((1..=52).contains(&week) || long) || !(1..=7).contains(&day) {
            return None;
        }
        let monday = first - weekday + if weekday > 3 { 7 } else { 0 };
        let days = monday + (week - 1) * 7 + day - 1;
        return (days <= count_days(9999, 12, 31)).then_some(days);
    }
    let month = i64::from(parse_digits(text, at, 2)?);
    at += 2;
    if dashed && byte_at(text, at) != b'-' {
        return None;
    }
    let day = i64::from(parse_digits(text, at + dash, 2)?);
    let length = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => 28 + i64::from(leap),
        _ => return None,
    };
    (1..=length).contains(&day).then(|| count_days(year, month, day))
}

/// Days from 1970-01-01 in the proleptic Gregorian calendar.
fn count_days(year: i64, month: i64, day: i64) -> i64 {
    let shifted = if month <= 2 { year - 1 } else { year };
    let era = shifted.div_euclid(400);
    let of_era = shifted - era * 400;
    let of_year = (153 * ((month + 9) % 12) + 2) / 5 + day - 1;
    era * 146_097 + of_era * 365 + of_era / 4 - of_era / 100 + of_year - 719_468
}

/// `HH[[:]MM[[:]SS]][.f]` from `at` up to `end`, as CPython's
/// `parse_hh_mm_ss_ff` reads it: hour, minute and second, the microseconds, and
/// whether the text goes on after what was read. One character of any kind may
/// follow a whole field at `end`.
fn parse_clock(text: &[u8], mut at: usize, end: usize) -> Option<([u32; 3], u32, bool)> {
    let mut fields = [0; 3];
    let mut colons = false;
    for i in 0..3 {
        fields[i] = parse_digits(text, at, 2)?;
        at += 2;
        let next = byte_at(text, at);
        at += 1;
        if i == 0 {
            colons = next == b':';
        }
        if at >= end {
            return Some((fields, 0, next != 0));
        }
        if colons && next == b':' {
            continue;
        }
        if next == b'.' || next == b',' {
            break;
        }
        if colons {
            return None;
        }
        at -= 1;
    }
    let length = (end - at).min(6);
    let micro = parse_digits(text, at, length)? * 10_u32.pow(6 - length as u32);
    at += length;
    while byte_at(text, at).is_ascii_digit() {
        at += 1;
    }
    Some((fields, micro, byte_at(text, at) != 0))
}
