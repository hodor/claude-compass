"""Tests for `compass terms`: growing candidate field words from seed papers,
counting a word's hits in titles and abstracts, and checking that a word
exists.

Adversarial themes: a keyword counted once per list instead of once per seed,
a seed with no terms breaking the run, a missing Semantic Scholar field
altering the OpenAlex counts, a multi-word term split or truncated by URL
syntax, a failed or unspent check read as "not found", a near-miss keyword
passing for an exact one, the doubtful boundary off by one, a key in output,
and a stopped service corrupting `--json` output.

Every service reply comes from the fake opener in
`fixtures/terms/fake_term_services.py`; no test opens a connection or reads a
real key. The command module is imported inside each test, so a missing
module fails that test alone.
"""

import json
import os
import re
import socket
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "terms"))

from fake_term_services import (  # noqa: E402
    FakeClock, FakeTermServices, TermWorld, make_seed, run_terms)

LAUNCHER = Path(TESTS_DIR).parent / "compass"
OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-5d21b7c4"
SEMANTIC_SENTINEL = "sentinel-semantic-90ae33f1"

SEED_DOIS = ["10.9999/terms-a", "10.9999/terms-b", "10.9999/terms-c",
             "10.9999/terms-d"]
GROUPS = ("not found", "unchecked", "doubtful", "use")

TERM_HITS = {
    "context engineering": 695,
    "contextual retrieval": 378,
    "rules in layers": 2,
    "r&d spending": 5,
    "twelve hit phrase": 12,
    "nineteen hit phrase": 19,
    "twenty hit phrase": 20,
    "single hit phrase": 1,
    "keyword only phrase": 0,
    "invented nonsense term": 0,
    "context engineering practice": 0,
}
TERM_KEYWORDS = ["context engineering", "rules in layers",
                 "retrieval augmented generation", "prompt design",
                 "keyword only phrase"]


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def build_world(s2_fields=False):
    """Four seeds. `context engineering` is a keyword of seeds a, b and c;
    `rules in layers` of b only; `natural language processing` a topic of a
    and c; `prompt design` is listed under both keywords and topics of c;
    seed d carries no terms."""
    return TermWorld(
        seeds=[
            make_seed(SEED_DOIS[0], "W7001", "d1b2c3d4e5f60001",
                      keywords=["context engineering",
                                "retrieval augmented generation"],
                      topics=["Natural Language Processing"],
                      fields=["Computer Science"]),
            make_seed(SEED_DOIS[1], "W7002", "d1b2c3d4e5f60002",
                      keywords=["context engineering", "rules in layers"],
                      topics=["Software Engineering Research"],
                      fields=["Computer Science"]),
            make_seed(SEED_DOIS[2], "W7003", "d1b2c3d4e5f60003",
                      keywords=["context engineering", "Prompt Design"],
                      topics=["Natural Language Processing", "Prompt Design"]),
            make_seed(SEED_DOIS[3], "W7004", "d1b2c3d4e5f60004"),
        ],
        hits=TERM_HITS, keywords=TERM_KEYWORDS, s2_fields=s2_fields)


def make_services(world=None, **options):
    clock = FakeClock()
    return FakeTermServices(world or build_world(), clock=clock,
                            **options), clock


def run_command(args, world=None, **options):
    """Run `terms` with fakes; return the run's pieces."""
    services, clock = make_services(world, **options)
    code, out, err = run_terms(args, services, clock)
    return {"code": code, "out": out, "err": err, "services": services}


def grow_args(*extra, seeds=SEED_DOIS):
    args = ["grow"]
    for seed in seeds:
        args += ["--seed", seed]
    return args + list(extra)


def normalise_name(text):
    return re.sub(r"[\s_-]+", " ", str(text).lower()).strip()


def squash(text):
    """Lower-case, percent-decoded, quote-free, single-spaced text."""
    text = urllib.parse.unquote_plus(str(text)).lower()
    text = text.replace('"', "").replace("'", "")
    return re.sub(r"\s+", " ", text).strip()


def numbers_for(text, term):
    """Every integer on every output line that names `term`."""
    found = set()
    for line in text.splitlines():
        if term.lower() in line.lower():
            found |= {int(n.replace(",", ""))
                      for n in re.findall(r"\d[\d,]*", line)}
    return found


def group_in_text(text, term):
    """The group (`use`, `doubtful`, `not found`, `unchecked`) a plain
    output puts `term` in, from an inline label on its line or the heading
    above it; `None` when the term is not listed."""
    wanted = normalise_name(term)
    current = None
    for line in text.splitlines():
        norm = normalise_name(line)
        heading = re.fullmatch(
            r"\W*(not found|unchecked|doubtful|use)\b[\W\d]*", norm)
        if heading:
            current = heading.group(1)
            continue
        if wanted in norm:
            inline = re.search(r"\b(not found|unchecked|doubtful|use)\b",
                               norm.replace(wanted, ""))
            if inline:
                return inline.group(1)
            if current:
                return current
    return None


def records_in(node):
    """Every dict in a parsed JSON value that has a string `term` field."""
    if isinstance(node, dict):
        if isinstance(node.get("term"), str):
            yield node
        for value in node.values():
            yield from records_in(value)
    elif isinstance(node, list):
        for value in node:
            yield from records_in(value)


def record_for(payload, term):
    wanted = normalise_name(term)
    matches = [r for r in records_in(payload)
               if normalise_name(r["term"]) == wanted]
    assert len(matches) == 1, (term, matches)
    return matches[0]


def group_in_json(node, term):
    """The group a parsed JSON value puts `term` in: as a list named for the
    group, or as a status string on the term's own record."""
    wanted = normalise_name(term)
    if isinstance(node, dict):
        for key, value in node.items():
            if normalise_name(key) in GROUPS and isinstance(value, list):
                for item in value:
                    name = item.get("term") if isinstance(item, dict) else item
                    if isinstance(name, str) and normalise_name(name) == wanted:
                        return normalise_name(key)
        if isinstance(node.get("term"), str) and (
                normalise_name(node["term"]) == wanted):
            for value in node.values():
                if isinstance(value, str) and normalise_name(value) in GROUPS:
                    return normalise_name(value)
        for value in node.values():
            found = group_in_json(value, term)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = group_in_json(value, term)
            if found:
                return found
    return None


def numbers_in_record(record):
    return {v for v in record.values()
            if isinstance(v, int) and not isinstance(v, bool)}


def seen_expression(services, term):
    """The search expression the fake received for `term`."""
    wanted = squash(term)
    matches = [c["expression"] for c in services.calls
               if c["expression"] and wanted in squash(c["expression"])]
    assert matches, (term, [c["url"] for c in services.calls])
    return matches[0]


# --- grow -------------------------------------------------------------------

@pytest.mark.parametrize("term,expected", [
    ("context engineering", 3),
    ("rules in layers", 1),
    ("natural language processing", 2),
    ("prompt design", 1),
])
def test_grow_counts_the_seeds_that_carry_each_term(term, expected):
    """Adversarial where: a keyword on 3 of 4 seeds counts another number, a
    topic is ignored, or a term listed under both keywords and topics of one
    seed counts twice (`prompt design` must be 1, not 2)."""
    run = run_command(grow_args("--rounds", "1"))
    assert run["code"] == 0, run["err"]
    assert expected in numbers_for(run["out"], term), run["out"]


def test_grow_does_not_credit_a_term_to_seeds_that_lack_it():
    """Adversarial where: the count is the number of seeds read (4) for
    every term, so a keyword on one seed reads as carried by all."""
    run = run_command(grow_args("--rounds", "1"))
    assert 4 not in numbers_for(run["out"], "rules in layers")
    assert 4 not in numbers_for(run["out"], "context engineering")


def test_grow_with_the_default_rounds_keeps_the_seed_counts():
    """Adversarial where: a second round re-counts terms from works found
    in round one, so the seed count of a term moves off 3."""
    run = run_command(grow_args())
    assert run["code"] == 0, run["err"]
    assert 3 in numbers_for(run["out"], "context engineering"), run["out"]
    assert 1 in numbers_for(run["out"], "rules in layers"), run["out"]


def test_grow_leaves_openalex_counts_alone_when_semantic_scholar_sends_no_fields():
    """Adversarial where: a Semantic Scholar reply without `fieldsOfStudy`
    raises, empties the term list, or injects an empty or placeholder term
    that changes the OpenAlex counts."""
    without = run_command(grow_args("--rounds", "1"))
    assert without["code"] == 0, without["err"]
    assert 3 in numbers_for(without["out"], "context engineering")
    assert 2 in numbers_for(without["out"], "natural language processing")
    assert "computer science" not in without["out"].lower()


def test_grow_adds_semantic_scholar_fields_of_study_to_the_counts():
    """Adversarial where: fields of study that Semantic Scholar does return
    are dropped, so `computer science` (on 2 of 4 seeds) is never counted;
    or they replace the OpenAlex terms instead of joining them."""
    run = run_command(grow_args("--rounds", "1"), world=build_world(True))
    assert run["code"] == 0, run["err"]
    assert 2 in numbers_for(run["out"], "computer science"), run["out"]
    assert 3 in numbers_for(run["out"], "context engineering"), run["out"]


def test_grow_still_prints_counts_when_semantic_scholar_is_rate_limited():
    """Adversarial where: a 429 from Semantic Scholar aborts the run with a
    nonzero exit or discards the OpenAlex terms."""
    run = run_command(grow_args("--rounds", "1"), s2_status=429,
                      retry_after=60)
    assert run["code"] == 0, run["err"]
    assert 3 in numbers_for(run["out"], "context engineering"), run["out"]


def test_grow_names_a_stopped_openalex_and_invents_no_counts():
    """Adversarial where: a 429 from OpenAlex exits nonzero, hides the stop,
    or prints terms that no reply supplied."""
    run = run_command(grow_args("--rounds", "1"), openalex_status=429,
                      retry_after=120)
    assert run["code"] == 0, run["err"]
    printed = run["out"] + run["err"]
    assert re.search(r"incomplete: \S*openalex\S* retry-after 120", printed,
                     re.I), printed
    assert "context engineering" not in printed.lower()
    assert len(run["services"].calls_to("openalex")) == 1


def test_grow_reads_a_seed_with_no_terms_without_failing():
    """Adversarial where: a seed whose `keywords` and `topics` lists are
    empty (seed d) raises or counts as a carrier of every term."""
    world = build_world()
    run = run_command(grow_args("--rounds", "1", seeds=[SEED_DOIS[3]]), world)
    assert run["code"] == 0, run["err"]
    assert "context engineering" not in run["out"].lower()


# --- count ------------------------------------------------------------------

def test_count_prints_each_terms_hits_and_the_query_that_ran():
    """Adversarial where: hits are attached to the wrong term, a count of 2
    reads as 695, or the printed query is not the expression sent."""
    run = run_command(["count", "context engineering", "rules in layers",
                       "contextual retrieval"])
    assert run["code"] == 0, run["err"]
    out = run["out"]
    assert 695 in numbers_for(out, "context engineering")
    assert 2 in numbers_for(out, "rules in layers")
    assert 378 in numbers_for(out, "contextual retrieval")
    assert 695 not in numbers_for(out, "rules in layers")
    assert 378 not in numbers_for(out, "context engineering")
    for term in ("context engineering", "rules in layers",
                 "contextual retrieval"):
        assert squash(seen_expression(run["services"], term)) in squash(out)


def test_count_sends_a_multi_word_term_with_an_ampersand_whole():
    """Adversarial where: an unencoded `&` ends the query at `r`, or the
    words are searched separately, so the count of `r&d spending` is not 5."""
    run = run_command(["count", "r&d spending"])
    assert run["code"] == 0, run["err"]
    assert 5 in numbers_for(run["out"], "r&d spending"), run["out"]
    assert "r&d spending" in squash(seen_expression(run["services"],
                                                    "r&d spending"))


def test_count_prints_zero_for_a_term_with_no_hits():
    """Adversarial where: a term with 0 hits is left out of the output or
    printed as an error, so the user cannot tell zero from unanswered."""
    run = run_command(["count", "invented nonsense term"])
    assert run["code"] == 0, run["err"]
    assert 0 in numbers_for(run["out"], "invented nonsense term"), run["out"]


def test_count_does_not_print_zero_when_openalex_stops():
    """Adversarial where: a 429 makes every term read as 0 hits, a count no
    reply gave."""
    run = run_command(["count", "context engineering", "rules in layers"],
                      openalex_status=429, retry_after=90)
    assert run["code"] == 0, run["err"]
    printed = run["out"] + run["err"]
    assert re.search(r"incomplete: \S*openalex\S* retry-after 90", printed,
                     re.I), printed
    assert 0 not in numbers_for(run["out"], "context engineering")
    assert 0 not in numbers_for(run["out"], "rules in layers")


# --- check ------------------------------------------------------------------

@pytest.mark.parametrize("term,group", [
    ("context engineering", "use"),
    ("Context Engineering", "use"),
    ("twenty hit phrase", "use"),
    ("nineteen hit phrase", "doubtful"),
    ("twelve hit phrase", "doubtful"),
    ("single hit phrase", "doubtful"),
    ("keyword only phrase", "doubtful"),
    ("invented nonsense term", "not found"),
    ("context engineering practice", "not found"),
])
def test_check_places_each_term_in_its_group(term, group):
    """Adversarial where: the doubtful boundary is off by one (19 hits is
    doubtful, 20 is use), a keyword with no hits is dropped as not found or
    promoted to use, a fuzzy keyword match (`context engineering` returned
    for `context engineering practice`) passes a term that does not exist,
    or the term's letter case changes its answer."""
    run = run_command(["check", term])
    assert run["code"] == 0, run["err"]
    assert group_in_text(run["out"], term) == group, run["out"]


def test_check_groups_several_terms_in_one_run_without_mixing_them():
    """Adversarial where: groups are computed for the last term only or
    each term takes the previous term's group."""
    terms = ["context engineering", "twelve hit phrase",
             "invented nonsense term"]
    run = run_command(["check"] + terms)
    assert run["code"] == 0, run["err"]
    groups = [group_in_text(run["out"], t) for t in terms]
    assert groups == ["use", "doubtful", "not found"], run["out"]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_check_marks_every_term_unchecked_when_openalex_fails(status):
    """Adversarial where: a failed lookup reads as zero hits, so a real term
    is declared `not found`; or the failure is retried per term."""
    terms = ["context engineering", "twelve hit phrase", "rules in layers"]
    run = run_command(["check"] + terms, openalex_status=status,
                      retry_after=120)
    assert run["code"] == 0, run["err"]
    for term in terms:
        assert group_in_text(run["out"], term) == "unchecked", run["out"]
    assert len(run["services"].calls_to("openalex")) == 1


def test_check_never_reads_terms_left_unqueried_by_the_budget_as_not_found():
    """Adversarial where: when the call budget ends mid-list the remaining
    terms print as `not found`, or the budget is exceeded, or the run
    crashes on the exhausted budget."""
    terms = [f"budget probe term {i:03d}" for i in range(250)]
    run = run_command(["check"] + terms)
    assert run["code"] == 0, run["err"]
    assert len(run["services"].calls) <= 200
    asked = " ".join(squash(c["url"]) for c in run["services"].calls)
    unqueried = [t for t in terms if t not in asked]
    assert unqueried, "the budget did not end the run"
    for term in unqueried:
        assert group_in_text(run["out"], term) != "not found", term


# --- --json -----------------------------------------------------------------

def test_grow_json_carries_each_terms_seed_count():
    """Adversarial where: `--json` prints the table as text, omits counts, or
    writes a count as a string."""
    run = run_command(grow_args("--rounds", "1", "--json"))
    assert run["code"] == 0, run["err"]
    payload = json.loads(run["out"])
    assert 3 in numbers_in_record(record_for(payload, "context engineering"))
    assert 1 in numbers_in_record(record_for(payload, "rules in layers"))
    assert 2 in numbers_in_record(
        record_for(payload, "natural language processing"))


def test_count_json_carries_hits_and_the_query_per_term():
    """Adversarial where: the JSON record has no hit number, or no query
    that ran."""
    run = run_command(["count", "context engineering", "rules in layers",
                       "--json"])
    assert run["code"] == 0, run["err"]
    payload = json.loads(run["out"])
    first = record_for(payload, "context engineering")
    assert 695 in numbers_in_record(first)
    assert 2 in numbers_in_record(record_for(payload, "rules in layers"))
    expression = squash(seen_expression(run["services"], "context engineering"))
    assert any(isinstance(v, str) and expression in squash(v)
               for v in first.values()), first


def test_check_json_carries_each_terms_group():
    """Adversarial where: `--json` drops the doubtful group, or lists a term
    in two groups."""
    terms = ["context engineering", "twelve hit phrase",
             "invented nonsense term"]
    run = run_command(["check"] + terms + ["--json"])
    assert run["code"] == 0, run["err"]
    payload = json.loads(run["out"])
    assert [group_in_json(payload, t) for t in terms] == [
        "use", "doubtful", "not found"]


def test_check_json_stays_parseable_and_marks_unchecked_when_a_service_stops():
    """Adversarial where: the `incomplete:` line is printed to stdout beside
    the JSON, so the skill cannot parse the output, or the stopped terms
    read as not found."""
    run = run_command(["check", "context engineering", "--json"],
                      openalex_status=429, retry_after=120)
    assert run["code"] == 0, run["err"]
    payload = json.loads(run["out"])
    assert group_in_json(payload, "context engineering") == "unchecked"


# --- keys -------------------------------------------------------------------

def command_args(name):
    return {"grow": grow_args("--rounds", "1"),
            "count": ["count", "context engineering"],
            "check": ["check", "context engineering"]}[name]


@pytest.mark.parametrize("name", ["grow", "count", "check"])
@pytest.mark.parametrize("failure", ["success", "error"])
def test_no_key_reaches_the_terminal_or_a_file(
        tmp_path, monkeypatch, name, failure):
    """Adversarial where: a request URL or header, quoted in an error line,
    puts either key in stdout, stderr or a file the run wrote."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    monkeypatch.chdir(tmp_path)
    options = {}
    if failure == "error":
        options = {"openalex_status": 500, "s2_status": 503,
                   "leak_in_errors": True}
    run = run_command(command_args(name), **options)
    assert run["services"].calls
    for text in (run["out"], run["err"]):
        assert OPENALEX_SENTINEL not in text
        assert SEMANTIC_SENTINEL not in text
    for path in tmp_path.rglob("*"):
        if path.is_file():
            content = path.read_bytes().decode("utf-8", "replace")
            assert OPENALEX_SENTINEL not in content, path
            assert SEMANTIC_SENTINEL not in content, path


def test_the_openalex_key_from_the_environment_reaches_the_request(monkeypatch):
    """Adversarial where: the command builds its own request and skips the
    shared client, so a set key is never sent and the keyless budget is
    spent."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    run = run_command(["count", "context engineering"])
    assert run["code"] == 0, run["err"]
    sent = [c["url"] + " " + " ".join(c["headers"].values())
            for c in run["services"].calls_to("openalex")]
    assert sent
    assert all(OPENALEX_SENTINEL in text for text in sent)


# --- input and registration -------------------------------------------------

@pytest.mark.parametrize("args", [
    [],
    ["bogus"],
    ["count"],
    ["check"],
    ["grow"],
    ["grow", "--seed", "not an identifier"],
    ["grow", "--seed", SEED_DOIS[0], "--rounds", "many"],
])
def test_bad_input_exits_one_names_the_usage_and_makes_no_request(args):
    """Adversarial where: a missing subcommand, term or seed, an unknown
    subcommand, a seed that is no identifier or a non-numeric `--rounds` is
    accepted, exits 2 (which blocks a hook), reaches the network before
    validation, or still answers `not built`."""
    run = run_command(args)
    assert run["code"] == 1
    assert run["services"].calls == []
    assert "not built" not in run["err"]
    assert "usage" in (run["err"] + run["out"]).lower() or all(
        name in run["err"] for name in ("grow", "count", "check"))


def test_an_unknown_subcommand_lists_the_three_that_exist():
    """Adversarial where: the error names no valid subcommand, so a typo
    gives the user nothing to correct to."""
    run = run_command(["bogus"])
    assert run["code"] == 1
    for name in ("grow", "count", "check"):
        assert name in run["err"], run["err"]


def test_terms_dispatches_from_the_launcher_and_rejects_a_missing_term(tmp_path):
    """Adversarial where: the launcher still answers the unbuilt stub, or a
    `count` with no term exits 0."""
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    env.pop(OPENALEX_ENV, None)
    env.pop(SEMANTIC_ENV, None)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "terms", "count"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        timeout=60)
    assert result.returncode == 1
    assert "not built" not in result.stderr
    assert "count" in result.stderr
