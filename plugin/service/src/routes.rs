//! The routes of a project's port. Each module of routes fills a table, and a
//! request is checked against them in this order: the Host and the Origin of a
//! post, which the server knows, then the form of the address, the token, the
//! size of the body, and the proof of a call, which is over the body. The route
//! then runs on its lane, away from the server loop.

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use crate::http::Request;
use crate::project::{FilePart, Memory, Shared};
use crate::server::{Answer, read_review_id};
use crate::{bar, calls, events, fault, pages, proof, writes};

/// The routes of every module.
pub const TABLES: &[&[Route]] =
    &[pages::ROUTES, bar::ROUTES, writes::ROUTES, events::ROUTES, calls::ROUTES, fault::inject::ROUTES];

/// The most bytes that a request brings to a route that takes no body.
const NO_BODY: u64 = 4096;

pub struct Route {
    pub method: &'static str,
    pub shape: Shape,
    pub access: Access,
    pub lane: Lane,
    pub body: Body,
    pub run: Run,
}

/// Answers a call. An error is the refusal to send.
pub type Run = fn(&mut Call<'_>) -> Result<Served, Answer>;

/// The form of an address. A tail is what follows the token, empty for none.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Shape {
    /// The whole path.
    #[allow(dead_code)]
    Fixed(&'static str),
    /// `/static/<name>`
    #[allow(dead_code)]
    Static,
    /// `/r/<id>/<token>[/<tail>]`
    Bar(&'static str),
    /// `/r/<id>/<i>/<token>[/<tail>]`
    Page(&'static str),
    /// `/r/<id>/<i>/<token>/files/<path>`
    #[allow(dead_code)]
    PageFiles,
}

/// Who may call a route.
#[derive(Clone, Copy, PartialEq)]
pub enum Access {
    #[allow(dead_code)]
    Anyone,
    /// A holder of the review's token.
    Token,
    /// A holder of the project's secret, whose proof is for the call of this name.
    #[allow(dead_code)]
    Proof(&'static str),
}

/// Where a route runs.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Lane {
    /// The worker of the project, one job at a time.
    Read,
    /// The worker too, for what a person looks at: a page, a bar, a file beside a
    /// page, a `/static/` file. It waits longer for a folder that is slow.
    #[cfg_attr(not(feature = "fault-injection"), allow(dead_code))]
    Page,
    /// A thread of its own.
    #[allow(dead_code)]
    Write,
}

/// What a route takes of a body, with the most bytes of it.
#[derive(Clone, Copy, PartialEq)]
pub enum Body {
    None,
    /// One of no given length gets 411, a larger one 413.
    #[allow(dead_code)]
    Open(u64),
    /// A larger one gets 403, as a wrong proof does.
    #[allow(dead_code)]
    Proved(u64),
}

/// The parts of an address that a route reads.
#[derive(Debug, Default, PartialEq)]
pub struct Address {
    /// The review id, empty when the address has none.
    pub id: String,
    /// The position of the document, as the address writes it.
    pub position: String,
    /// The name of a `Static` address, or the path of a `PageFiles` one, as the
    /// address writes it.
    pub rest: String,
}

/// A request that passed the checks.
pub struct Call<'a> {
    pub ground: Ground<'a>,
    pub request: Request,
    pub address: Address,
}

/// What a route and a check work with.
pub struct Ground<'a> {
    #[cfg_attr(not(feature = "fault-injection"), allow(dead_code))]
    pub project: &'a Arc<Shared>,
    /// What the read lane keeps between its jobs. On the write lane it is a new
    /// one, so a post reads its files anew and finds no bar viewer.
    pub memory: &'a mut Memory,
    /// Set by a route that changed what a held connection of the project may
    /// have to be told: each is checked.
    pub wakes: bool,
}

/// What a route gives.
pub enum Served {
    #[cfg_attr(not(feature = "fault-injection"), allow(dead_code))]
    Answer(Answer),
    /// The answer whose body is that part of a file.
    #[allow(dead_code)]
    File(Answer, FilePart),
    /// The connection stays open.
    Hold(Hold),
}

/// How a connection is held open.
pub struct Hold {
    /// The folder of the page's document, whose changes run the check too.
    pub folder: Option<PathBuf>,
    /// The bytes sent at once.
    pub opening: Vec<u8>,
    pub check: Box<dyn Check>,
}

/// What a held connection does. It runs on the read lane, one at a time: once
/// after the hold, after a change of a file of the review folder or of the
/// page's folder, at the time it named, and when a route wakes the project.
/// While its client has much yet to take, it waits.
pub trait Check: Send {
    fn check(&mut self, ground: &mut Ground<'_>) -> News;

    /// The client closed the connection.
    fn leave(&mut self, _ground: &mut Ground<'_>) {}

    /// The last bytes to send when the project is released. It runs on the server
    /// loop, so it reads no file and waits for nothing.
    fn stop(&mut self) -> Vec<u8> {
        Vec::new()
    }
}

/// What a check found.
#[derive(Default)]
pub struct News {
    /// The bytes to send.
    pub bytes: Vec<u8>,
    /// Whether the connection ends once they are sent.
    pub ends: bool,
    /// The time after which to check again though nothing changed.
    pub again: Option<Duration>,
}

/// Reads the form of `path` on a port with the secret `secret`. The error is the
/// status to refuse with: 403 for a review's address without its token.
fn read_form(path: &str, secret: &str) -> Result<(Form, Address), u16> {
    if let Some(name) = path.strip_prefix("/static/") {
        return Ok((Form::Static, Address { rest: name.to_string(), ..Address::default() }));
    }
    let Some(review) = path.strip_prefix("/r/") else {
        return Ok((Form::Fixed, Address::default()));
    };
    let parts: Vec<&str> = review.splitn(4, '/').collect();
    let id = read_review_id(parts[0]).ok_or(403_u16)?;
    let token = proof::review_token(secret, &id);
    let opens = |at: usize| parts.get(at).is_some_and(|given| proof::same(given.as_bytes(), token.as_bytes()));
    if opens(1) {
        let tail = parts[2..].join("/");
        return Ok((Form::Bar(tail), Address { id, ..Address::default() }));
    }
    if !opens(2) {
        return Err(403);
    }
    let tail = parts.get(3).copied().unwrap_or_default();
    let rest = tail.strip_prefix("files/").unwrap_or_default().to_string();
    Ok((Form::Page(tail.to_string()), Address { id, position: parts[1].to_string(), rest }))
}

/// The form of one address, with its tail.
enum Form {
    Fixed,
    Static,
    Bar(String),
    Page(String),
}

/// Whether an address of `form`, whose path is `path`, has the shape `shape`.
fn has_shape(form: &Form, path: &str, shape: Shape) -> bool {
    match (form, shape) {
        (Form::Fixed, Shape::Fixed(whole)) => path == whole,
        (Form::Static, Shape::Static) => true,
        (Form::Bar(tail), Shape::Bar(wanted)) => tail == wanted,
        (Form::Page(tail), Shape::Page(wanted)) => tail == wanted,
        (Form::Page(tail), Shape::PageFiles) => tail.starts_with("files/"),
        _ => false,
    }
}

/// The route of `tables` for `request` on a port with the secret `secret`, once
/// its address, its token and the declared size of its body are right. The error
/// is the status to refuse with.
pub fn find(tables: &[&'static [Route]], request: &Request, secret: &str) -> Result<(&'static Route, Address), u16> {
    let (form, address) = read_form(&request.path, secret)?;
    let mut fitting =
        tables.iter().flat_map(|table| table.iter()).filter(|route| has_shape(&form, &request.path, route.shape));
    let Some(route) = fitting.clone().find(|route| route.method == request.method) else {
        let is_open = matches!(form, Form::Fixed | Form::Static) && fitting.next().is_some();
        return Err(if is_open { 405 } else { 404 });
    };
    let length = request.length.unwrap_or(0);
    let refusal = match route.body {
        Body::None => (length > NO_BODY).then_some(413),
        Body::Open(_) if request.length.is_none() => Some(411),
        Body::Open(most) => (length > most).then_some(413),
        Body::Proved(most) => (length > most).then_some(403),
    };
    refusal.map_or(Ok((route, address)), Err)
}

#[cfg(test)]
mod tests {
    use super::*;

    const MB: u64 = 1024 * 1024;

    fn run(_: &mut Call<'_>) -> Result<Served, Answer> {
        Err(Answer::refusal(500))
    }

    const fn row(method: &'static str, shape: Shape, lane: Lane, body: Body) -> Route {
        Route { method, shape, access: Access::Token, lane, body, run }
    }

    const ROWS: &[Route] = &[
        row("GET", Shape::Bar(""), Lane::Read, Body::None),
        row("GET", Shape::Page(""), Lane::Read, Body::None),
        row("GET", Shape::PageFiles, Lane::Read, Body::None),
        row("POST", Shape::Page("message"), Lane::Write, Body::Open(4 * MB)),
        row("POST", Shape::Bar("verdict"), Lane::Write, Body::Open(MB)),
        row("POST", Shape::Fixed("/command"), Lane::Write, Body::Open(4 * MB)),
        row("POST", Shape::Fixed("/arrive"), Lane::Read, Body::Proved(4096)),
        row("GET", Shape::Static, Lane::Read, Body::None),
    ];

    fn ask(method: &str, path: &str, length: Option<u64>) -> Result<(Shape, Address), u16> {
        let path = path.replace("<t>", &proof::review_token("secret", "a1"));
        let request = Request { method: method.into(), path, length, ..Request::default() };
        find(&[&[], ROWS], &request, "secret").map(|(route, address)| (route.shape, address))
    }

    fn address(id: &str, position: &str, rest: &str) -> Address {
        Address { id: id.into(), position: position.into(), rest: rest.into() }
    }

    #[test]
    fn a_body_is_limited_by_its_route_and_only_once_the_token_is_right() {
        let refused = |method, path, length| ask(method, path, length).err();
        for (path, most, over) in [
            ("/r/a1/0/<t>/message", 4 * MB, 413),
            ("/r/a1/<t>/verdict", MB, 413),
            ("/command", 4 * MB, 413),
            ("/arrive", 4096, 403),
        ] {
            assert_eq!(refused("POST", path, Some(most)), None, "{path}");
            assert_eq!(refused("POST", path, Some(most + 1)), Some(over), "{path}");
            assert_eq!(refused("POST", path, None), (over == 413).then_some(411), "{path}");
        }
        assert_eq!(refused("GET", "/static/a.js", Some(NO_BODY + 1)), Some(413));
        assert_eq!(refused("POST", "/r/a1/0/no/message", None), Some(403));
        assert_eq!(refused("POST", "/r/a1/no/verdict", Some(u64::MAX)), Some(403));
        assert_eq!(refused("POST", "/r/a1/<t>/unknown", None), Some(404));
    }

    #[test]
    fn one_slash_after_a_token_names_the_same_page_or_bar() {
        for path in ["/r/a1/<t>", "/r/a1/<t>/", "/r/%611/<t>"] {
            assert_eq!(ask("GET", path, None), Ok((Shape::Bar(""), address("a1", "", ""))), "{path}");
        }
        for path in ["/r/a1/12/<t>", "/r/a1/12/<t>/"] {
            assert_eq!(ask("GET", path, None), Ok((Shape::Page(""), address("a1", "12", ""))), "{path}");
        }
        for path in ["/r/a1/<t>//", "/r/a1/12/<t>//", "/r/a1/<t>/verdict/", "/r/a1/12/<t>/message/"] {
            assert_eq!(ask("GET", path, None).err(), Some(404), "{path}");
        }
        assert_eq!(ask("GET", "/r/a1//<t>", None), Ok((Shape::Page(""), address("a1", "", ""))));
        assert_eq!(ask("GET", "/r/a1/1/2/<t>", None).err(), Some(403));
    }

    #[test]
    fn a_wrong_method_is_told_only_of_an_address_that_needs_no_token() {
        assert_eq!(ask("GET", "/command", None).err(), Some(405));
        assert_eq!(ask("POST", "/static/a.js", None).err(), Some(405));
        assert_eq!(ask("GET", "/commands", None).err(), Some(404));
        assert_eq!(ask("GET", "/r/a1/<t>/verdict", None).err(), Some(404));
    }

    #[test]
    fn the_rest_of_an_address_is_what_it_writes() {
        let files = ask("GET", "/r/a1/3/<t>/files/a%20b/../c.png", None);
        assert_eq!(files, Ok((Shape::PageFiles, address("a1", "3", "a%20b/../c.png"))));
        assert_eq!(ask("GET", "/static/0a.js", None), Ok((Shape::Static, address("", "", "0a.js"))));
    }
}
