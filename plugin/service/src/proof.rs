//! The proofs a client and the service exchange, by the rules of
//! `ping_proof` in Compass's `reviewserve.py` and of `prove`, `prove_call` in
//! `reviewpost.py`: a secret is never sent, only the hex HMAC-SHA256 under it of
//! a purpose, a `NUL` and a message.

use std::collections::HashMap;
use std::io;
use std::time::{Duration, Instant};

use sha2::{Digest, Sha256};

/// How long a one-time challenge can be spent.
const CHALLENGE_LIFE: Duration = Duration::from_secs(30);
/// The hex digits of a challenge: 32 random, 16 of its deadline, 32 of its
/// signature.
const HEAD_DIGITS: usize = 48;
const SIGNATURE_DIGITS: usize = 32;
const BLOCK: usize = 64;

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The hex HMAC-SHA256 under `key` of the `parts`, one after the other.
fn hmac(key: &[u8], parts: &[&[u8]]) -> String {
    let mut block = [0_u8; BLOCK];
    if key.len() > BLOCK {
        block[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(block.map(|byte| byte ^ 0x36));
    for part in parts {
        inner.update(part);
    }
    let mut outer = Sha256::new();
    outer.update(block.map(|byte| byte ^ 0x5c));
    outer.update(inner.finalize());
    hex(&outer.finalize())
}

/// The token in the address of the review `id`, as `token_for` of
/// `reviewserve.py` makes it.
pub fn review_token(secret: &str, id: &str) -> String {
    hmac(secret.as_bytes(), &[id.as_bytes()])
}

/// What `/ping?nonce=<nonce>` answers with.
pub fn ping_proof(secret: &str, nonce: &str) -> String {
    hmac(secret.as_bytes(), &[b"ping\0compass-review\0", nonce.as_bytes()])
}

/// The `proof` of a service that takes no nonce, the form in which an older
/// release answers every `/ping`.
pub fn fixed_ping_proof(secret: &str) -> String {
    hmac(secret.as_bytes(), &[b"ping\0compass-review"])
}

/// The token in the address of the main page and of its links, under the machine
/// secret.
pub fn page_token(secret: &str) -> String {
    hmac(secret.as_bytes(), &[b"home\0compass-review"])
}

/// The proof of one `POST /<name>` to the service on `port`, over the
/// service's one-time `challenge` and the body.
pub fn call_proof(secret: &str, name: &str, port: u16, challenge: &str, body: &[u8]) -> String {
    let head = format!("{name}\0{port}\0{challenge}\0");
    hmac(secret.as_bytes(), &[head.as_bytes(), body])
}

/// Whether `given` is `wanted`, in a time that does not tell where they differ.
pub fn same(given: &[u8], wanted: &[u8]) -> bool {
    given.len() == wanted.len() && given.iter().zip(wanted).fold(0, |differ, (a, b)| differ | (a ^ b)) == 0
}

pub fn random<const N: usize>() -> io::Result<[u8; N]> {
    let mut bytes = [0; N];
    getrandom::fill(&mut bytes).map_err(|error| io::Error::other(error.to_string()))?;
    Ok(bytes)
}

/// A new secret, in the form of Python's `secrets.token_urlsafe(32)`.
pub fn new_secret() -> io::Result<String> {
    const LETTERS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let bytes = random::<32>()?;
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let group = (0..3).fold(0_u32, |group, at| group << 8 | u32::from(chunk.get(at).copied().unwrap_or(0)));
        for digit in 0..=chunk.len() {
            out.push(char::from(LETTERS[(group >> (18 - 6 * digit) & 63) as usize]));
        }
    }
    Ok(out)
}

/// The one-time values the service hands out in its `/ping` answers, each for
/// one call to the port that handed it out. A challenge holds its deadline and a
/// signature under a key of this process, so handing one out keeps nothing.
pub struct Challenges {
    key: [u8; 32],
    started: Instant,
    /// Those spent and still in time, with their deadlines.
    spent: HashMap<String, u64>,
}

impl Challenges {
    pub fn new() -> io::Result<Self> {
        Ok(Self { key: random()?, started: Instant::now(), spent: HashMap::new() })
    }

    fn now(&self) -> u64 {
        u64::try_from(self.started.elapsed().as_millis()).unwrap_or(u64::MAX)
    }

    fn sign(&self, port: u16, head: &str) -> String {
        let mut signature = hmac(&self.key, &[&port.to_be_bytes(), head.as_bytes()]);
        signature.truncate(SIGNATURE_DIGITS);
        signature
    }

    pub fn issue(&self, port: u16) -> io::Result<String> {
        let deadline = self.now().saturating_add(CHALLENGE_LIFE.as_millis() as u64);
        let head = format!("{}{deadline:016x}", hex(&random::<16>()?));
        let signature = self.sign(port, &head);
        Ok(head + &signature)
    }

    /// Whether `port` handed out `challenge`, it is in time and is not spent;
    /// it is spent now.
    pub fn spend(&mut self, port: u16, challenge: &str) -> bool {
        if challenge.len() != HEAD_DIGITS + SIGNATURE_DIGITS || !challenge.is_ascii() {
            return false;
        }
        let (head, signature) = challenge.split_at(HEAD_DIGITS);
        if !same(signature.as_bytes(), self.sign(port, head).as_bytes()) {
            return false;
        }
        let Ok(deadline) = u64::from_str_radix(&head[32..], 16) else {
            return false;
        };
        let now = self.now();
        self.spent.retain(|_, until| *until >= now);
        deadline >= now && self.spent.insert(challenge.to_string(), deadline).is_none()
    }
}
