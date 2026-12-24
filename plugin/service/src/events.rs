//! The routes that hold a page's connection open: the event stream of a page and
//! the live request of its bar.

use std::path::PathBuf;

use crate::http::write_stream_head;
use crate::routes::{Access, Body, Call, Check, Ground, Hold, Lane, News, Route, Served, Shape};
use crate::server::{Answer, decode_query};
use crate::waiting::NoPage;

pub const ROUTES: &[Route] = &[
    Route {
        method: "GET",
        shape: Shape::Page("events"),
        access: Access::Token,
        lane: Lane::Read,
        body: Body::None,
        run: open_stream,
    },
    Route {
        method: "GET",
        shape: Shape::Bar("live"),
        access: Access::Token,
        lane: Lane::Read,
        body: Body::None,
        run: open_live,
    },
];

/// The folder of the document of the page that `call` addresses, a page of a
/// review that is not over; None when it is not watched.
pub fn find_page_folder(call: &mut Call<'_>) -> Result<Option<PathBuf>, Answer> {
    call.ground.memory.files.open_page(&call.address.id, &call.address.position).map_err(|refused| {
        Answer::refusal(match refused {
            NoPage::Over => 410,
            NoPage::NotANumber => 400,
            NoPage::Unknown | NoPage::NotListed => 404,
        })
    })
}

/// `GET /r/<id>/<i>/<token>/events`: the event stream of a page of a review that
/// is not over, opened by the event `hello`.
fn open_stream(call: &mut Call<'_>) -> Result<Served, Answer> {
    let folder = find_page_folder(call)?;
    let mut opening = Vec::new();
    write_stream_head(&mut opening, "");
    opening.extend_from_slice(b"event: hello\ndata: {}\n\n");
    Ok(Served::Hold(Hold { folder, opening, check: Box::new(Quiet) }))
}

/// `GET /r/<id>/<token>/live?page=<page id>`: the request that a bar of any
/// review keeps open.
fn open_live(call: &mut Call<'_>) -> Result<Served, Answer> {
    if !has_page_id(&call.request.query) {
        return Err(Answer::refusal(400));
    }
    Ok(Served::Hold(Hold { folder: None, opening: Vec::new(), check: Box::new(Quiet) }))
}

/// A held connection that has nothing to tell.
struct Quiet;

impl Check for Quiet {
    fn check(&mut self, _: &mut Ground<'_>) -> News {
        News::default()
    }
}

/// Whether `query` names the page by 8 to 40 letters and digits.
fn has_page_id(query: &str) -> bool {
    let id = query
        .split('&')
        .filter_map(|field| field.split_once('='))
        .find(|(name, value)| !value.is_empty() && decode_query(name) == b"page")
        .map(|(_, value)| decode_query(value));
    id.is_some_and(|id| (8..=40).contains(&id.len()) && id.iter().all(u8::is_ascii_alphanumeric))
}
