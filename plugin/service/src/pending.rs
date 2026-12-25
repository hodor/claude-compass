//! The projects a service before this one handed on. Each is attached until it
//! is served or known to be gone; an attach that fails otherwise is made again
//! after a pause that grows.

use std::time::{Duration, Instant};

use mio::Token;

const FIRST_PAUSE: Duration = Duration::from_secs(1);
const LONGEST_PAUSE: Duration = Duration::from_secs(60);

struct Project {
    vault: String,
    port: u16,
    /// The attach at work on it.
    attach: Option<Token>,
}

#[derive(Default)]
pub struct Pending {
    projects: Vec<Project>,
    retry_at: Option<Instant>,
    pause: Duration,
}

impl Pending {
    /// The projects of `listed`, each a vault and its port.
    pub fn new(listed: Vec<(String, u16)>) -> Self {
        let projects = listed.into_iter().map(|(vault, port)| Project { vault, port, attach: None }).collect();
        Self { projects, ..Self::default() }
    }

    pub fn is_empty(&self) -> bool {
        self.projects.is_empty()
    }

    pub fn listed(&self) -> impl Iterator<Item = (String, u16)> {
        self.projects.iter().map(|project| (project.vault.clone(), project.port))
    }

    /// Gives each project with no attach at work one, named by `token`, and
    /// returns each name with its vault.
    pub fn start(&mut self, mut token: impl FnMut() -> Token) -> Vec<(Token, String)> {
        self.retry_at = None;
        let idle = self.projects.iter_mut().filter(|project| project.attach.is_none());
        idle.map(|project| (*project.attach.insert(token()), project.vault.clone())).collect()
    }

    /// Takes the status the attach `token` was answered with: the project is
    /// dropped once it is served (200), gone (404) or another service's (409).
    /// None when `token` names no attach of these, else whether one was
    /// dropped.
    pub fn settle(&mut self, token: Token, status: u16, now: Instant) -> Option<bool> {
        let at = self.projects.iter().position(|project| project.attach == Some(token))?;
        if matches!(status, 200 | 404 | 409) {
            self.projects.remove(at);
            return Some(true);
        }
        self.projects[at].attach = None;
        if self.retry_at.is_none() {
            self.pause = (self.pause * 2).clamp(FIRST_PAUSE, LONGEST_PAUSE);
            self.retry_at = Some(now + self.pause);
        }
        Some(false)
    }

    /// Drops the project of `vault`; None when it was not held, else the attach
    /// at work on it.
    pub fn remove(&mut self, vault: &str) -> Option<Option<Token>> {
        let at = self.projects.iter().position(|project| project.vault == vault)?;
        let attach = self.projects.remove(at).attach;
        if self.projects.is_empty() {
            self.retry_at = None;
        }
        Some(attach)
    }

    /// Takes the attaches at work off their projects, which stay listed, and
    /// returns them.
    pub fn halt(&mut self) -> Vec<Token> {
        self.retry_at = None;
        self.projects.iter_mut().filter_map(|project| project.attach.take()).collect()
    }

    /// Drops every project, and returns the attaches at work on them.
    pub fn clear(&mut self) -> Vec<Token> {
        self.retry_at = None;
        self.projects.drain(..).filter_map(|project| project.attach).collect()
    }

    /// When the attaches that failed are to be made again.
    pub fn retry_at(&self) -> Option<Instant> {
        self.retry_at
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn start(pending: &mut Pending, from: usize) -> Vec<Token> {
        let mut next = from;
        let named = pending.start(|| {
            next += 1;
            Token(next)
        });
        named.into_iter().map(|(token, _)| token).collect()
    }

    fn listed() -> Pending {
        Pending::new(["a", "b", "c", "d"].iter().zip(1..).map(|(vault, port)| (vault.to_string(), port)).collect())
    }

    #[test]
    fn a_project_stays_until_it_is_served_gone_or_taken() {
        let (mut pending, now) = (listed(), Instant::now());
        let tokens = start(&mut pending, 0);
        for (token, status) in tokens.iter().zip([200, 404, 409, 503]) {
            pending.settle(*token, status, now);
        }
        assert_eq!(pending.listed().collect::<Vec<_>>(), [("d".to_string(), 4)]);
        assert_eq!(pending.retry_at(), Some(now + FIRST_PAUSE));
        assert_eq!(pending.settle(tokens[0], 200, now), None);
    }

    #[test]
    fn the_pause_between_attaches_doubles_up_to_the_longest() {
        let (mut pending, now) = (Pending::new(vec![("a".to_string(), 1)]), Instant::now());
        let mut pauses = Vec::new();
        for from in 0..8 {
            let tokens = start(&mut pending, from);
            assert_eq!(pending.retry_at(), None);
            pending.settle(tokens[0], 500, now);
            pauses.push(pending.retry_at().map(|at| (at - now).as_secs()));
        }
        assert_eq!(pauses, [1, 2, 4, 8, 16, 32, 60, 60].map(Some));
    }

    #[test]
    fn dropping_projects_names_the_attaches_at_work_on_them() {
        let mut pending = listed();
        let tokens = start(&mut pending, 0);
        assert_eq!(pending.remove("b"), Some(Some(tokens[1])));
        assert_eq!(pending.clear(), [tokens[0], tokens[2], tokens[3]]);
        assert!(pending.is_empty());
    }

    #[test]
    fn a_halt_ends_the_attaches_and_keeps_every_project_listed() {
        let mut pending = listed();
        let tokens = start(&mut pending, 0);
        assert_eq!(pending.halt(), tokens);
        assert_eq!(pending.halt(), []);
        assert_eq!(pending.listed().count(), 4);
    }

    #[test]
    fn a_served_vault_is_dropped_and_leaves_no_timer() {
        let (mut pending, now) = (Pending::new(vec![("a".to_string(), 1)]), Instant::now());
        let tokens = start(&mut pending, 0);
        pending.settle(tokens[0], 503, now);
        assert_eq!(pending.remove("b"), None);
        assert_eq!(pending.remove("a"), Some(None));
        assert!(pending.is_empty() && pending.retry_at().is_none());
    }
}
