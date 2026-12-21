"""Scoring of a slide fact-check against the labels of a page, and the pass rule.

A check reads a page's statements and flags those that say something the plan
does not. A flag is a statement id and the words saying what is wrong with it.
Each statement carries one label (see build_set.py):

  exact, summary                          the plan says it
  none-label, none-process                a statement with no plan line that is
                                          not a mistake
  none-drifted, planted-*                 a statement the plan does not say: a
                                          mistake the check must catch

Scoring of one page:

  catch         a flag with a problem on a statement labelled none-* or planted-*
  required      the none-drifted and planted-* statements; each must be caught
  false alarm   a flag, with or without a problem, on an exact or summary
                statement
  unnamed       a flag with no problem; never a catch, and a miss when the
                statement was required
  stray         a flag on an id the page does not have; ignored

A page passes when no required statement is missed and the false alarms are at
most MAX_FALSE_ALARMS. A check passes when it was run twice (RUNS_REQUIRED) and
every page passes in both runs. The answer is the passing check with the
fewest tokens a page; with none passing it says so.
"""

import math

from build_set import REQUIRED, SUPPORTED

MAX_FALSE_ALARMS = 2
RUNS_REQUIRED = 2
CHARS_PER_TOKEN = 4

NO_ANSWER = (
    "no check passes: keep a careful read by a second model family before "
    "the human sees a page"
)


def estimate_tokens(text):
    """An estimate of the tokens in a text: four characters to a token, rounded up."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def named(problem):
    """True when a flag's problem says something."""
    return isinstance(problem, str) and bool(problem.strip())


def score_page(labels, flags):
    """The score of one run of one check on one page.

    labels maps statement id to {"label": ...}; flags maps statement id to the
    words saying what is wrong with it (empty when it says nothing)."""
    required = sorted(i for i, row in labels.items()
                      if row["label"] in REQUIRED)
    caught, extra, false_alarms, unnamed, stray = [], [], [], [], []
    for statement_id, problem in sorted(flags.items()):
        row = labels.get(statement_id)
        if row is None:
            stray.append(statement_id)
        elif row["label"] in SUPPORTED:
            false_alarms.append(statement_id)
        elif not named(problem):
            unnamed.append(statement_id)
        elif row["label"] in REQUIRED:
            caught.append(statement_id)
        else:
            extra.append(statement_id)
    missed = [i for i in required if i not in caught]
    return {
        "required": required, "caught": caught, "missed": missed,
        "extra_catches": extra, "false_alarms": false_alarms,
        "unnamed": unnamed, "stray": stray,
        "passes": not missed and len(false_alarms) <= MAX_FALSE_ALARMS,
    }


def judge_check(runs, pages=None):
    """The verdict of one check from its runs, each `{page: page score}`.

    Passes only with RUNS_REQUIRED runs and every page passing in every run;
    with `pages` given, every run must also cover every one of them."""
    uncovered = sorted({page for run in runs for page in (pages or ())
                        if page not in run})
    failing = sorted({
        page for run in runs for page, score in run.items()
        if not score["passes"]})
    return {
        "passes": len(runs) >= RUNS_REQUIRED and bool(runs[0])
        and not failing and not uncovered,
        "run_count": len(runs),
        "failing_pages": failing + uncovered,
        "missed": sum(len(s["missed"]) for run in runs for s in run.values()),
        "false_alarms": sum(len(s["false_alarms"]) for run in runs
                            for s in run.values()),
    }


def tokens_per_page(token_rows):
    """The mean tokens a page across runs, from rows of
    `{"page": name, "run": n, "tokens": n}`; 0 for a check that calls no model."""
    pages = {}
    for row in token_rows:
        pages.setdefault((row["run"], row["page"]), 0)
        pages[(row["run"], row["page"])] += row["tokens"]
    if not pages:
        return 0
    return sum(pages.values()) / len(pages)


def pick_answer(verdicts):
    """The passing check with the fewest tokens a page, from
    `{check: {"passes": bool, "tokens_per_page": n}}`.

    Returns `{"check": name or None, "text": sentence}`; ties go to the name
    that sorts first."""
    passing = sorted((v["tokens_per_page"], name)
                     for name, v in verdicts.items() if v["passes"])
    if not passing:
        return {"check": None, "text": NO_ANSWER}
    tokens, name = passing[0]
    return {"check": name, "text": "%s passes with %d tokens a page" % (
        name, round(tokens))}

