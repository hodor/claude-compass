//! The table of the routes of a project's port. Each module of routes fills a
//! part of it, and the server checks a request against it: the Host, the Origin
//! of a post, the shape of the address, the token or the proof, the size of the
//! body, and then runs the route on its lane.
#![allow(dead_code)]

use crate::server::Answer;
use crate::{bar, calls, events, pages, writes};

/// The routes of every module.
pub const TABLES: &[&[Route]] = &[pages::ROUTES, bar::ROUTES, writes::ROUTES, events::ROUTES, calls::ROUTES];

pub struct Route {
    pub method: &'static str,
    pub shape: Shape,
    pub access: Access,
    pub lane: Lane,
    pub body: Body,
    pub run: fn(&mut Call) -> Result<Served, Answer>,
}

/// The form of an address. A tail is what follows the token, empty for none.
#[derive(Clone, Copy, PartialEq)]
pub enum Shape {
    /// The whole path.
    Fixed(&'static str),
    /// `/static/<name>`
    Static,
    /// `/r/<id>/<token>[/<tail>]`
    Bar(&'static str),
    /// `/r/<id>/<i>/<token>[/<tail>]`
    Page(&'static str),
    /// `/r/<id>/<i>/<token>/files/<path>`
    PageFiles,
}

/// Who may call a route.
#[derive(Clone, Copy, PartialEq)]
pub enum Access {
    Anyone,
    /// A holder of the review's token.
    Token,
    /// A holder of the project's secret, whose proof is for the call of this name.
    Proof(&'static str),
}

/// Where a route runs.
#[derive(Clone, Copy, PartialEq)]
pub enum Lane {
    /// The worker of the project, one job at a time.
    Read,
    /// A thread of its own.
    Write,
}

/// What a route takes of a body, with the most bytes of it.
#[derive(Clone, Copy, PartialEq)]
pub enum Body {
    None,
    /// One of no given length gets 411, a larger one 413.
    Open(usize),
    /// A larger one gets 403, as a wrong proof does.
    Proved(usize),
}

/// A request that passed the checks.
pub struct Call {
    /// The review id of the address, empty when it has none.
    pub id: String,
    /// The position of the document, as the address writes it.
    pub position: String,
    /// The name of a `Static` address, or the path of a `PageFiles` one.
    pub rest: String,
}

/// What a route gives.
pub enum Served {
    Answer(Answer),
}
