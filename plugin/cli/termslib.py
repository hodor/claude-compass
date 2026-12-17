"""Candidate field words for a research search: growing them from known good
papers, counting their hits and checking that each exists.

- `grow` reads the keywords and topics OpenAlex lists for each seed, and the
  fields of study Semantic Scholar lists when it returns them, and counts how
  many seeds carry each term; a paper named more than once is one seed.
  Rounds after the first search the works that match the most widely carried
  terms, leaving out the broad fields of study, and collect the terms those
  works carry.
- `count` asks OpenAlex how many works carry a term in their title or
  abstract.
- `check` places each term in a group: `use` (20 or more hits), `doubtful`
  (1 to 19 hits, or an OpenAlex keyword with no hits), `not found` (no hits
  and no keyword) or `unchecked` (the service stopped or the call budget ended
  before the term was answered). A failed or unspent lookup is never read as
  `not found`.

Transport, pacing, keys and the call budget come from `citelib.Client`. Keys
are read from the environment only and go only into the request; no request
URL or exception text is returned.
"""

import re
import unicodedata
import urllib.parse

import citelib
import sourceslib

OPENALEX = citelib.OPENALEX
SEMANTIC = citelib.SEMANTIC

DEFAULT_MAX_CALLS = citelib.DEFAULT_MAX_CALLS
DEFAULT_ROUNDS = 2
MIN_HITS = 20
GROW_QUERIES_PER_ROUND = 5
GROW_PAGE = 25
KEYWORD_PAGE = 25

GROUPS = ("use", "doubtful", "not found", "unchecked")

_OPENALEX_BASE = citelib.OPENALEX_ROOT.rsplit("/", 1)[0]
_SEED_SELECT = "id,doi,keywords,topics"
_WORK_SELECT = "id,keywords,topics"
_SEMANTIC_FIELDS = "externalIds,fieldsOfStudy,s2FieldsOfStudy"


# --- terms -----------------------------------------------------------------

def normalise_term(value):
    """A term in Unicode composed form (NFC), lower-cased, with runs of
    whitespace reduced to one space."""
    text = unicodedata.normalize("NFC", str(value or ""))
    return re.sub(r"\s+", " ", text).strip().lower()


def unique_terms(values):
    """The non-blank terms of `values` in order, one per normalised form,
    each in the form it was first given."""
    seen, found = set(), []
    for value in values:
        key = normalise_term(value)
        if key and key not in seen:
            seen.add(key)
            found.append(str(value).strip())
    return found


def split_terms(terms):
    """`(usable, refused)`: `terms` divided into those with at least one
    letter or digit and those made only of punctuation, which have no phrase
    to search for."""
    usable = [t for t in terms if any(ch.isalnum() for ch in t)]
    refused = [t for t in terms if not any(ch.isalnum() for ch in t)]
    return usable, refused


def search_filter(term):
    """The OpenAlex filter that matches `term` as a phrase in titles and
    abstracts. A comma, pipe, quote or backslash would end the filter value or
    escape its closing quote, so each reads as a space."""
    phrase = re.sub(r'[,|"\\]', " ", term)
    phrase = re.sub(r"\s+", " ", phrase).strip()
    return f'title_and_abstract.search:"{phrase}"'


# --- requests --------------------------------------------------------------

def _openalex_get(client, path, params):
    """The decoded JSON of an OpenAlex request, or `None` when the service
    stopped, did not know the path or sent something unreadable."""
    params = dict(params)
    key = sourceslib.api_key(citelib.OPENALEX_ENV)
    if key:
        params["api_key"] = key
    request = sourceslib._get_request(_OPENALEX_BASE + path, params=params)
    body = client._json(OPENALEX, request)
    return body if isinstance(body, dict) else None


def _names(items):
    """Display names from an OpenAlex `keywords` or `topics` list."""
    names = []
    for item in items if isinstance(items, list) else []:
        name = item.get("display_name") if isinstance(item, dict) else None
        if isinstance(name, str) and normalise_term(name):
            names.append(name)
    return names


def _openalex_seed(client, ident):
    """`{id, doi, keywords, topics}` OpenAlex lists for the work `ident`
    names, or `None` when OpenAlex gave no record."""
    quoted = urllib.parse.quote(ident, safe=":/.")
    body = _openalex_get(client, "/works/" + quoted, {"select": _SEED_SELECT})
    if body is None:
        return None
    work_id = body.get("id")
    work_id = work_id.rstrip("/").rsplit("/", 1)[-1].upper() if isinstance(
        work_id, str) else ""
    return {"id": work_id, "doi": citelib.normalise_doi(body.get("doi")),
            "keywords": _names(body.get("keywords")),
            "topics": _names(body.get("topics"))}


def _semantic_seed(client, ident):
    """`{doi, arxiv, fields}` Semantic Scholar lists for the paper `ident`
    names, or `None` when it gave no record."""
    quoted = urllib.parse.quote(ident, safe=":/.")
    request = client._semantic_request("/" + quoted,
                                       {"fields": _SEMANTIC_FIELDS})
    body = client._json(SEMANTIC, request)
    if not isinstance(body, dict):
        return None
    fields = [name for name in body.get("fieldsOfStudy") or []
              if isinstance(name, str)]
    for item in body.get("s2FieldsOfStudy") or []:
        name = item.get("category") if isinstance(item, dict) else None
        if isinstance(name, str):
            fields.append(name)
    external = body.get("externalIds")
    external = external if isinstance(external, dict) else {}
    return {"doi": citelib.normalise_doi(external.get("DOI")),
            "arxiv": citelib.normalise_arxiv(external.get("ArXiv")),
            "fields": fields}


def read_seed(client, kind, value):
    """What both services say about one seed: `{"keywords": [...], "topics":
    [...], "fields": [...], "read": bool, "ids": {...}, "stopped": bool}`.
    `ids` holds the identifiers (`doi:...`, `openalex:W...`, `arxiv:...`) the
    services gave for the work. A seed one service cannot take directly is
    asked of that service by the DOI or arXiv id the other service returned.
    When the call budget ends partway, `stopped` is true and the fields hold
    what the earlier requests returned."""
    found = {"openalex": None, "semantic": None}
    stopped = False
    try:
        ident = citelib._service_ident(OPENALEX, kind, value)
        asked_openalex = ident is not None
        if asked_openalex:
            found["openalex"] = _openalex_seed(client, ident)
        ident = citelib._service_ident(SEMANTIC, kind, value)
        asked_semantic = ident is not None
        if asked_semantic:
            found["semantic"] = _semantic_seed(client, ident)
        semantic = found["semantic"]
        if not asked_openalex and semantic and semantic["doi"]:
            found["openalex"] = _openalex_seed(client, "doi:" + semantic["doi"])
        openalex = found["openalex"]
        if not asked_semantic and openalex and openalex["doi"]:
            found["semantic"] = _semantic_seed(client, "DOI:" + openalex["doi"])
    except citelib.BudgetExhausted:
        stopped = True
    openalex = found["openalex"] or {}
    semantic = found["semantic"] or {}
    ids = set()
    for label, text in (("doi", openalex.get("doi")),
                        ("doi", semantic.get("doi")),
                        ("openalex", openalex.get("id")),
                        ("arxiv", semantic.get("arxiv"))):
        if text:
            ids.add(f"{label}:{text}")
    return {"keywords": openalex.get("keywords", []),
            "topics": openalex.get("topics", []),
            "fields": semantic.get("fields", []),
            "read": bool(openalex or semantic), "ids": ids,
            "stopped": stopped}


# --- grow ------------------------------------------------------------------

def _seed_terms(info):
    """`{normalised term: (display form, set of source kinds)}` for one
    seed; a term listed under several kinds counts once."""
    terms = {}
    for kind, names in (("keyword", info["keywords"]),
                        ("topic", info["topics"]),
                        ("field", info["fields"])):
        for name in names:
            key = normalise_term(name)
            if not key:
                continue
            terms.setdefault(key, (name.strip(), set()))[1].add(kind)
    return terms


def _grow_round(client, term, seen_terms):
    """The terms carried by works matching `term` in their title or abstract,
    `{normalised term: [display form, works carrying it]}`, leaving out the
    terms in `seen_terms`; `None` when the service gave no answer."""
    body = _openalex_get(client, "/works", {
        "filter": search_filter(term), "per-page": str(GROW_PAGE),
        "select": _WORK_SELECT})
    if body is None:
        return None
    works = [w for w in body.get("results") or [] if isinstance(w, dict)]
    found = {}
    for work in works:
        names = _names(work.get("keywords")) + _names(work.get("topics"))
        for key in {normalise_term(n) for n in names}:
            if key in seen_terms:
                continue
            display = next(n for n in names if normalise_term(n) == key)
            entry = found.setdefault(key, [display.strip(), 0])
            entry[1] += 1
    return found


def grow(client, seeds, rounds):
    """Grow candidate terms from `seeds`, a list of `(kind, value)`.

    Returns `{"seeds_read": n, "unread": [value...], "repeated": [value...],
    "terms": [...], "grown": [...], "stopped": bool}`. Every seed lands in
    exactly one of `seeds_read`, `unread` (no service gave a record, or the
    call budget ended first) and `repeated` (a paper an earlier seed already
    named, by the same id or by another id the services tie to it). Each
    `terms` record has `term`, `seeds` (the number of seeds carrying it) and
    `sources`; each `grown` record has `term`, `works` (matching works
    carrying it, summed over every search) and `query` (the first term whose
    search found it).
    """
    counts, shown, kinds = {}, {}, {}
    seeds_read, unread, repeated, stopped = 0, [], [], False
    asked, known_ids = set(), set()
    for kind, value in seeds:
        if (kind, value) in asked:
            repeated.append(value)
            continue
        if stopped:
            unread.append(value)
            continue
        asked.add((kind, value))
        info = read_seed(client, kind, value)
        stopped = info["stopped"]
        if not info["read"]:
            unread.append(value)
            continue
        if info["ids"] & known_ids:
            repeated.append(value)
            continue
        known_ids |= info["ids"]
        seeds_read += 1
        for key, (display, found_kinds) in _seed_terms(info).items():
            counts[key] = counts.get(key, 0) + 1
            shown.setdefault(key, display)
            kinds.setdefault(key, set()).update(found_kinds)

    terms = [{"term": shown[key], "seeds": counts[key],
              "sources": sorted(kinds[key])} for key in counts]
    terms.sort(key=lambda r: (-r["seeds"], normalise_term(r["term"])))

    grown = {}
    searched = set()
    for _ in range(max(rounds, 1) - 1):
        if stopped:
            break
        pool = [normalise_term(r["term"]) for r in terms
                if "field" not in r["sources"]
                and normalise_term(r["term"]) not in searched]
        pool += sorted((k for k in grown if k not in searched),
                       key=lambda k: -grown[k][1])
        batch = pool[:GROW_QUERIES_PER_ROUND]
        if not batch:
            break
        for key in batch:
            searched.add(key)
            display = shown.get(key) or grown[key][0]
            try:
                found = _grow_round(client, display, set(counts))
            except citelib.BudgetExhausted:
                stopped = True
                break
            if found is None:
                continue
            for new_key, (name, works) in found.items():
                entry = grown.setdefault(new_key, [name, 0, display])
                entry[1] += works

    grown_records = [{"term": name, "works": works, "query": query}
                     for name, works, query in grown.values()]
    grown_records.sort(key=lambda r: (-r["works"], normalise_term(r["term"])))
    return {"seeds_read": seeds_read, "unread": unread, "repeated": repeated,
            "terms": terms, "grown": grown_records, "stopped": stopped}


# --- count and check -------------------------------------------------------

def count_hits(client, term):
    """`(hits, query)`: OpenAlex's count of works carrying `term` in title or
    abstract, or `None` for hits when the service gave no answer."""
    query = search_filter(term)
    body = _openalex_get(client, "/works", {
        "filter": query, "per-page": "1", "select": "id"})
    meta = body.get("meta") if body else None
    hits = meta.get("count") if isinstance(meta, dict) else None
    if isinstance(hits, bool) or not isinstance(hits, int):
        hits = None
    return hits, query


def is_keyword(client, term):
    """Whether OpenAlex holds `term` as a keyword: a keyword whose name equals
    the term once case and spacing are set aside. A keyword that only shares
    words with the term does not count. `None` when the service gave no
    answer or an answer without a list of keywords."""
    body = _openalex_get(client, "/keywords", {
        "search": term, "per-page": str(KEYWORD_PAGE)})
    results = body.get("results") if body else None
    if not isinstance(results, list):
        return None
    wanted = normalise_term(term)
    return any(normalise_term(item.get("display_name")) == wanted
               for item in results if isinstance(item, dict))


def count_terms(client, terms):
    """One record per term: `term`, `hits` (`None` when unanswered) and
    `query`. Returns `(records, stopped)`; `stopped` is true when the call
    budget ended the run."""
    records, stopped = [], False
    for term in terms:
        record = {"term": term, "hits": None, "query": search_filter(term)}
        if not stopped:
            try:
                record["hits"], record["query"] = count_hits(client, term)
            except citelib.BudgetExhausted:
                stopped = True
        records.append(record)
    return records, stopped


def seed_group(seeds):
    """The group a grown term falls in: `use` when two or more seeds carry
    it, `doubtful` when one does."""
    return "use" if seeds > 1 else "doubtful"


def group_for(hits, keyword):
    """The group for a term with `hits` matches and `keyword` (`True`,
    `False` or `None` for unanswered); `None` when the evidence is not in."""
    if hits is None:
        return "unchecked"
    if hits >= MIN_HITS:
        return "use"
    if hits > 0 or keyword:
        return "doubtful"
    if keyword is None:
        return "unchecked"
    return "not found"


def check_terms(client, terms):
    """One record per term: `term`, `group`, `hits`, `keyword` and `query`. Returns
    `(records, stopped)`."""
    records, stopped = [], False
    for term in terms:
        record = {"term": term, "group": "unchecked", "hits": None,
                  "keyword": None, "query": search_filter(term)}
        if not stopped:
            try:
                hits, record["query"] = count_hits(client, term)
                record["hits"] = hits
                if hits == 0:
                    record["keyword"] = is_keyword(client, term)
            except citelib.BudgetExhausted:
                stopped = True
            record["group"] = group_for(record["hits"], record["keyword"])
        records.append(record)
    return records, stopped
