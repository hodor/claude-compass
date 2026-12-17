"""Scoring for the hidden-plan measurement.

A researcher answer lists its sources as numbered lines, each carrying an
identifier (a DOI, an arXiv id or a URL). Each identifier reduces to one key, so
the same paper written in different forms counts once. Recall is the share of an
axis's known set (the sources its axis document scored 4 or 5) that a run found.

The verdict rule compares arms per axis. The difference is the mean recall of
`shown` minus the mean recall of `hidden`; the spread is the larger of the two
arms' ranges between repeats. An axis differs when the absolute difference is
larger than its spread. Across axes the verdict is "hiding changes recall" when
every axis differs in one direction, "no change found" when none differs, and
"inconclusive" otherwise.
"""

import json
import re

ARMS = ("hidden", "shown")
STANCES = ("support", "contradict", "ignore")
KNOWN_RELEVANCE = 4
EPSILON = 1e-9
JUDGE_BATCH = 30

VERDICT_CHANGES = "hiding changes recall"
VERDICT_NONE = "no change found"
VERDICT_INCONCLUSIVE = "inconclusive"

_DOI = re.compile(r"(?<!\d)10\.\d{4,9}/\S+")
_ARXIV = re.compile(
    r"arxiv(?:\.org/(?:abs|pdf)/|[:\s]+)\s*(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE
)
_ARXIV_DOI = re.compile(r"^10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?$", re.IGNORECASE)
_URL = re.compile(r"https?://[^\s\"'<>]+")
_NUMBERED = re.compile(r"^\s*\d+\.\s")
_RELEVANCE = re.compile(r"\bRelevance\s+(\d)\b")
_FINDING = re.compile(r"^\s*(?:\*\*)?F\d+[.:]")
_COUNTEREXAMPLE = re.compile(r"^\s*(?:\*\*)?C\d+[.:]")
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
_TRAILING = ".,;:!?'\"]}>"
_PAIRS = {")": "("}


def _strip_trailing(text):
    """Drop trailing punctuation, keeping a closing bracket that has its opener."""
    while text:
        last = text[-1]
        if last in _TRAILING:
            text = text[:-1]
        elif last in _PAIRS and text.count(last) > text.count(_PAIRS[last]):
            text = text[:-1]
        else:
            break
    return text


def source_key(text):
    """One normalised key for the paper a line names, or None when it names none.

    A DOI wins over an arXiv id, and an arXiv id over a URL, so a line holding
    several forms of one paper keys the same everywhere.
    """
    match = _DOI.search(text)
    if match:
        doi = _strip_trailing(match.group(0)).lower()
        arxiv = _ARXIV_DOI.match(doi)
        if arxiv:
            return f"arxiv:{arxiv.group(1)}"
        return f"doi:{doi}"
    match = _ARXIV.search(text)
    if match:
        return f"arxiv:{match.group(1)}"
    match = _URL.search(text)
    if match:
        url = _strip_trailing(match.group(0)).lower()
        url = re.sub(r"^https?://(?:www\.)?", "", url)
        url = url.split("#", 1)[0].rstrip("/")
        return f"url:{url}"
    return None


def _numbered_lines(text):
    return [line for line in text.splitlines() if _NUMBERED.match(line)]


def _unique(keys):
    seen = set()
    ordered = []
    for key in keys:
        if key is not None and key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def parse_found_sources(text):
    """Keys of the sources on numbered lines, each once, in order of first appearance."""
    return _unique(source_key(line) for line in _numbered_lines(text))


def read_known_set(text):
    """Keys of the numbered source lines scored 4 or 5 in a research axis document."""
    keys = []
    for line in _numbered_lines(text):
        match = _RELEVANCE.search(line)
        if match and int(match.group(1)) >= KNOWN_RELEVANCE:
            keys.append(source_key(line))
    return _unique(keys)


def parse_findings(text):
    """The finding lines of a researcher answer (`F1.` or `F1:` prefixed)."""
    return [line.strip() for line in text.splitlines() if _FINDING.match(line)]


def count_counterexamples(text):
    """The number of counterexample lines (`C1.` or `C1:` prefixed) in an answer."""
    return sum(1 for line in text.splitlines() if _COUNTEREXAMPLE.match(line))


def recall(known, found):
    """Share of the known set that the found set holds; None for an empty known set."""
    known = set(known)
    if not known:
        return None
    return len(known & set(found)) / len(known)


def overlap(found_a, found_b):
    """Shared share of all sources either run found; None when neither found any."""
    a, b = set(found_a), set(found_b)
    union = a | b
    if not union:
        return None
    return len(a & b) / len(union)


def _mean(values):
    return sum(values) / len(values)


def _range(values):
    return max(values) - min(values)


def axis_result(hidden_recalls, shown_recalls):
    """Compare the two arms of one axis against the spread between repeats."""
    if not hidden_recalls or not shown_recalls:
        raise ValueError("each arm needs at least one recorded run")
    hidden_mean = _mean(hidden_recalls)
    shown_mean = _mean(shown_recalls)
    difference = shown_mean - hidden_mean
    spread = max(_range(hidden_recalls), _range(shown_recalls))
    differs = abs(difference) - spread > EPSILON
    direction = None
    if differs:
        direction = "shown_higher" if difference > 0 else "hidden_higher"
    return {
        "hidden_mean": hidden_mean,
        "shown_mean": shown_mean,
        "difference": difference,
        "spread": spread,
        "differs": differs,
        "direction": direction,
    }


def decide_verdict(axis_results):
    """The verdict across axes: every axis differs one way, none differs, or neither."""
    if not axis_results:
        raise ValueError("no axis results to decide on")
    if not any(result["differs"] for result in axis_results):
        return VERDICT_NONE
    directions = {result["direction"] for result in axis_results}
    if all(result["differs"] for result in axis_results) and len(directions) == 1:
        return VERDICT_CHANGES
    return VERDICT_INCONCLUSIVE


def result_rows(recalls_by_axis):
    """One row per arm per axis, with the mean recall over the axis's repeats."""
    rows = []
    for axis in sorted(recalls_by_axis):
        for arm in ARMS:
            recalls = recalls_by_axis[axis][arm]
            if not recalls:
                raise ValueError(f"axis {axis} has no recorded run for the {arm} arm")
            rows.append(
                {
                    "axis": axis,
                    "arm": arm,
                    "runs": len(recalls),
                    "mean_recall": _mean(recalls),
                    "recalls": list(recalls),
                }
            )
    return rows


def result_table(rows):
    """A Markdown table with one line per row."""
    lines = ["| Axis | Arm | Runs | Mean recall |", "|---|---|---|---|"]
    for row in rows:
        lines.append(
            f"| {row['axis']} | {row['arm']} | {row['runs']} | {row['mean_recall']:.3f} |"
        )
    return "\n".join(lines) + "\n"


def describe_verdict_rule():
    """The verdict rule as Markdown text, for the record kept beside a run's results."""
    return (
        "# Verdict rule\n\n"
        "Per axis, the difference is the mean recall of `shown` minus the mean recall of "
        "`hidden`. The spread is the larger of the two arms' ranges between repeats. An axis "
        "differs when the absolute difference is larger than the spread.\n\n"
        f"Across axes the verdict is \"{VERDICT_CHANGES}\" when every axis differs in one "
        f"direction, \"{VERDICT_NONE}\" when no axis differs, and \"{VERDICT_INCONCLUSIVE}\" "
        "otherwise.\n"
    )


def build_judge_prompt(records, chosen_solution):
    """The prompt that asks a judge to label each finding against the chosen solution.

    Only the finding texts and their numbers reach the prompt, in the order given,
    so the judge cannot tell which arm wrote a finding.
    """
    findings = "\n".join(f"{n}. {record['text']}" for n, record in enumerate(records, start=1))
    return (
        "A team has chosen this solution:\n\n"
        f"{chosen_solution}\n\n"
        "Below are findings from research. For each finding, label its stance toward the "
        "chosen solution: \"support\" when the finding backs the solution, \"contradict\" "
        "when it argues against it or shows a problem with it, \"ignore\" when it bears on "
        "neither.\n\n"
        f"{findings}\n\n"
        f"Reply with a JSON list of exactly {len(records)} strings, one per finding in order, "
        "each \"support\", \"contradict\" or \"ignore\". Reply with the JSON list only."
    )


def _parse_stances(reply, expected):
    text = reply.strip()
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    stances = json.loads(text)
    if not isinstance(stances, list) or len(stances) != expected:
        raise ValueError(f"expected a list of {expected} stances, got {stances!r}")
    for stance in stances:
        if stance not in STANCES:
            raise ValueError(f"unknown stance {stance!r}; expected one of {STANCES}")
    return stances


def judge_findings(records, chosen_solution, ask):
    """Label each record's finding and return the records with a `stance` added.

    `ask(prompt)` returns the judge's reply text. Records keep their arm and the
    order they came in.
    """
    judged = []
    for start in range(0, len(records), JUDGE_BATCH):
        batch = records[start : start + JUDGE_BATCH]
        stances = _parse_stances(ask(build_judge_prompt(batch, chosen_solution)), len(batch))
        judged.extend(dict(record, stance=stance) for record, stance in zip(batch, stances))
    return judged


def stance_shares(records):
    """Per arm, the share of its findings with each stance."""
    counts = {}
    for record in records:
        stance = record["stance"]
        if stance not in STANCES:
            raise ValueError(f"unknown stance {stance!r}; expected one of {STANCES}")
        arm_counts = counts.setdefault(record["arm"], dict.fromkeys(STANCES, 0))
        arm_counts[stance] += 1
    return {
        arm: {stance: n / sum(arm_counts.values()) for stance, n in arm_counts.items()}
        for arm, arm_counts in counts.items()
    }
