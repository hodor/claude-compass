//! The page a person is shown in place of one whose project's folder does not
//! answer. It says so and loads its address again by itself, later each time.

use crate::assets::Assets;
use crate::pyvalue;
use crate::server::Answer;

/// The file of the asset folder that holds the words of the page.
pub const WORDS: &str = "words.json";
/// The most seconds after which the page loads again.
const LATEST: u64 = 30;

/// The seconds to the next load, when pages of the project were refused
/// `refused` times since the last one that came.
fn wait_after(refused: u32) -> u64 {
    (1 << refused.clamp(1, 5)).min(LATEST)
}

/// The page in the words of `assets`, whose folder is read.
pub fn build(assets: &Assets, refused: u32) -> Answer {
    let text = assets.open().and_then(|folder| folder.read(WORDS)).ok();
    let words = text.and_then(|bytes| String::from_utf8(bytes).ok()).and_then(|text| pyvalue::loads(&text));
    let word = |name| words.as_ref()?.get("unreachable")?.get(name)?.as_str();
    format(word("title").unwrap_or_default(), word("text").unwrap_or_default(), refused)
}

/// The page with no words, for when they cannot be read.
pub fn build_bare(refused: u32) -> Answer {
    format("", "", refused)
}

fn format(title: &str, text: &str, refused: u32) -> Answer {
    let escape = |text: &str| text.replace('&', "&amp;").replace('<', "&lt;");
    let (title, text, wait) = (escape(title), escape(text), wait_after(refused));
    let body = format!(
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">\
         <meta http-equiv=\"refresh\" content=\"{wait}\">\
         <meta name=\"color-scheme\" content=\"dark light\"><title>{title}</title>\
         <style>body{{font:16px/1.5 system-ui,sans-serif;max-width:34em;margin:20vh auto;padding:0 1em}}</style>\
         </head><body><h1>{title}</h1><p role=\"status\">{text}</p></body></html>\n"
    );
    let headers = "X-Frame-Options: SAMEORIGIN\r\nContent-Security-Policy: default-src 'none'; \
                   style-src 'unsafe-inline'; frame-ancestors 'self'\r\n";
    Answer { kind: "text/html; charset=utf-8", headers: headers.into(), body: body.into(), ..Answer::refusal(503) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_page_that_waits_loads_again_later_each_time() {
        assert_eq!([0, 1, 2, 3, 4, 5, 6, u32::MAX].map(wait_after), [2, 2, 4, 8, 16, 30, 30, 30]);
        let page = format("a <b> & c", "d", 3);
        let body = String::from_utf8(page.body).unwrap();
        assert!(page.status == 503 && body.contains("http-equiv=\"refresh\" content=\"8\""), "{body}");
        assert!(body.contains("<title>a &lt;b> &amp; c</title>"), "{body}");
    }
}
