"""Recover what each collected note was a reply to.

Every note in the pool answered something: the question of a review gate, one
passage of a document, or one option on a choice page. This script looks that
up and writes, per note id, a record with these fields:

  asked        what Compass had asked the human
  about_title  the title of the document the note was about
  about        one plain sentence saying what that document was
  passage      the exact text the note was attached to
  after        one plain sentence on what the repository shows happened next
  confidence   per field: "found", "partly" or "not found"

Review requests and verdicts are read from the review folder. Documents are read
from git at the commit the request names, else from the working tree. Every
sentence comes from a document's own frontmatter, a request title or a commit
subject; nothing is written by the script.

  python build_contexts.py [--notes FILE] [--review-dir DIR] [--issue FILE]
                           [--repo DIR] [--out DIR]

Writes OUT/contexts.json (note id to record) and OUT/pool.json (the notes, each
with an id; a note that had none gets "<review id>.<file number>"). OUT is a
`.compass/tmp/note-kind` folder: the records hold the human's private words.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from build_sample import DEFAULT_OUT, REPO_ROOT, check_out_dir

FIELDS = ("asked", "about", "passage", "after")
FOUND, PARTLY, NOT_FOUND = "found", "partly", "not found"
CHOICE_PAGES = {
    "choices-research": os.environ.get("COMPASS_CHOICES_RESEARCH") or ".compass/research/CHOICES-research.md",
    "choices-visual": os.environ.get("COMPASS_CHOICES_VISUAL") or ".compass/research/CHOICES-visual.md",
}
ISSUE_NAME = "the review design notes"
QUOTE_KEYS = ("quote", "text", "selection", "passage", "anchor")
CHECKBOX = re.compile(r"^\s*- \[[ xX]\]\s*")
DEFAULT_NOTES = REPO_ROOT / ".compass" / "tmp" / "research-fb-gap-051" / "notes.json"
DEFAULT_REVIEW_DIR = REPO_ROOT / ".compass" / "tmp" / "review"
DEFAULT_ISSUE = REPO_ROOT / ".compass" / "tmp" / "research-fb-gap-051" / "issue89.txt"


def run_git(repo, *args):
    """The output of `git -C repo args`, or None when git fails."""
    try:
        done = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def path_candidates(file):
    """Repository paths a document path may mean; old requests are relative to `.compass/`."""
    path = str(file).replace("\\", "/").lstrip("/")
    if path.startswith(".compass/"):
        return [path]
    return [".compass/" + path, path]


def read_json(path):
    """The JSON in a file, None when it is missing or broken."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def parse_frontmatter(text):
    """The `key: value` pairs of a document's frontmatter, values as plain strings."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    pairs, index = {}, 1
    while index < len(lines) and lines[index].strip() != "---":
        match = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", lines[index])
        index += 1
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value[:1] in (">", "|"):
            block = []
            while index < len(lines) and (not lines[index].strip() or lines[index][:1] in " \t"):
                block.append(lines[index].strip())
                index += 1
            value = " ".join(part for part in block if part)
        elif value[:1] == '"':
            try:
                value = json.loads(value)
            except ValueError:
                value = value.strip('"')
        elif value[:1] == "'" and value[-1:] == "'" and len(value) > 1:
            value = value[1:-1].replace("''", "'")
        pairs[key] = value
    return pairs


def first_heading(text):
    """The first level-one heading of a document, outside its frontmatter."""
    lines = text.lstrip("\ufeff").splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), 0)
        lines = lines[end + 1 :]
    for line in lines:
        if line.startswith("# "):
            return line[2:].strip()
    return ""


def document_info(text, base):
    """Title, one-sentence summary and confidence of a document's text.

    base is the confidence of where the text came from. A title taken from the
    first heading, or a missing summary, lowers it to "partly".
    """
    meta = parse_frontmatter(text)
    title, summary = meta.get("title", ""), meta.get("summary", "")
    confidence = base
    if not title:
        title = first_heading(text)
        confidence = PARTLY if base == FOUND else base
    if not summary and confidence == FOUND:
        confidence = PARTLY
    if not title and not summary:
        return "", "", NOT_FOUND
    return title, summary, confidence


def read_at_commit(repo, commit, file):
    """The text of a document at a commit, None when the commit or file is gone."""
    if not commit:
        return None
    for path in path_candidates(file):
        text = run_git(repo, "show", f"{commit}:{path}")
        if text is not None:
            return text
    return None


def read_current(repo, file):
    """The text of a document in the working tree, found by path, else by its unique file name."""
    root = Path(repo)
    for path in path_candidates(file):
        target = root / path
        if target.is_file():
            return target.read_text(encoding="utf-8", errors="replace")
    name = Path(str(file).replace("\\", "/")).name
    vault = root / ".compass"
    if name and vault.is_dir():
        hits = [
            p
            for p in vault.rglob(name)
            if p.is_file() and "tmp" not in p.relative_to(vault).parts[:1]
        ]
        if len(hits) == 1:
            return hits[0].read_text(encoding="utf-8", errors="replace")
    return None


def describe_document(repo, file, commit):
    """(title, summary, confidence, text) of a document.

    The text at the commit gives "found"; the working-tree text, used when the
    commit or the file at it is gone, gives "partly"; neither gives "not found".
    """
    text = read_at_commit(repo, commit, file)
    base = FOUND
    if text is None:
        text, base = read_current(repo, file), PARTLY
    if text is None:
        return "", "", NOT_FOUND, None
    title, summary, confidence = document_info(text, base)
    return title, summary, confidence, text


def next_commit_line(repo, file, at):
    """The subject of the first commit touching a document after time `at`, else ""."""
    try:
        moment = datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return ""
    log = run_git(repo, "log", "--format=%ct%x09%s", "--", *path_candidates(file))
    later = []
    for line in (log or "").splitlines():
        stamp, _, subject = line.partition("\t")
        if stamp.isdigit() and int(stamp) > moment:
            later.append((int(stamp), subject.strip()))
    if not later:
        return ""
    return f'The next change to this document in the project history: "{min(later)[1]}".'


def empty_record():
    return {
        "asked": "",
        "about_title": "",
        "about": "",
        "passage": "",
        "after": "",
        "confidence": {field: NOT_FOUND for field in FIELDS},
    }


def set_field(record, field, text, confidence):
    """Store a field's text with its confidence; empty text is "not found"."""
    text = (text or "").strip()
    record[field] = text
    record["confidence"][field] = confidence if text else NOT_FOUND


def set_about(record, title, summary, confidence):
    """Store the document title and sentence; the confidence is "not found" when both are empty."""
    record["about_title"] = (title or "").strip()
    record["about"] = (summary or "").strip()
    has_text = bool(record["about_title"] or record["about"])
    record["confidence"]["about"] = confidence if has_text else NOT_FOUND


def gate_text(title, why):
    """The question of a gate, with what it said to check in one document when that is words."""
    title = (title or "").strip()
    why = str(why).strip() if why is not None else ""
    if why and not why.isdigit():
        return f"{title}\nFor this document: {why}" if title else why
    return title


def request_files(request):
    """Every document path of a request: its main file, then its listed files."""
    files = []
    for entry in [{"file": request.get("file")}] + list(request.get("files") or []):
        path = entry.get("file") if isinstance(entry, dict) else None
        if isinstance(path, str) and path not in files:
            files.append(path)
    return files


def why_of(request, file):
    """The `why` a request gives for one document, None when there is none."""
    wanted = set(path_candidates(file))
    for entry in request.get("files") or []:
        if isinstance(entry, dict) and wanted & set(path_candidates(str(entry.get("file", "")))):
            return entry.get("why")
    return None


def locate_subject(text, request, verdict):
    """(document path, comment, how) the note was written on.

    how is "comment" (a comment entry holds the note), "note" (a per-document
    note in the verdict holds it), "prefix" (the note starts with a document
    name), or "gate" (the request's main file).
    """
    wanted = text.strip()
    for comment in verdict.get("comments") or []:
        if isinstance(comment, dict) and str(comment.get("note", "")).strip() == wanted:
            return comment.get("file") or request.get("file"), comment, "comment"
    for entry in verdict.get("files") or []:
        note = str(entry.get("note") or "").strip() if isinstance(entry, dict) else ""
        if note and note in wanted:
            return entry.get("file"), None, "note"
    match = re.match(r"\s*([^\s:]+):\s", text)
    if match:
        for path in request_files(request) + [
            e.get("file", "") for e in verdict.get("files") or [] if isinstance(e, dict)
        ]:
            if path and Path(path.replace("\\", "/")).stem == match.group(1):
                return path, None, "prefix"
    return request.get("file"), None, "gate"


def line_passage(doc_text, number):
    """Line `number` (from 1) of a document with its quote marker removed, else ""."""
    lines = doc_text.splitlines()
    if not 1 <= number <= len(lines):
        return ""
    return re.sub(r"^\s*>\s?", "", lines[number - 1]).strip()


def verdict_record(note, request, verdict, repo):
    """The record of a note written on a review gate."""
    record = empty_record()
    file, comment, how = locate_subject(note["text"], request, verdict)
    if not isinstance(file, str) or not file:
        return record
    why = why_of(request, file)
    set_field(record, "asked", gate_text(request.get("title"), why), FOUND)
    title, summary, confidence, doc_text = describe_document(repo, file, request.get("commit"))
    if confidence == FOUND and how == "gate" and len(request_files(request)) > 1:
        confidence = PARTLY
    set_about(record, title, summary, confidence)
    if comment:
        for key in QUOTE_KEYS:
            if isinstance(comment.get(key), str) and comment[key].strip():
                set_field(record, "passage", comment[key], FOUND)
                break
        else:
            number = str(comment.get("line", "")).strip()
            if number.isdigit() and doc_text and confidence == FOUND:
                set_field(record, "passage", line_passage(doc_text, int(number)), FOUND)
    if not record["passage"] and str(why or "").strip().isdigit() and doc_text and confidence == FOUND:
        set_field(record, "passage", line_passage(doc_text, int(str(why).strip())), PARTLY)
    set_field(record, "after", next_commit_line(repo, file, verdict.get("at")), FOUND)
    return record


def find_partial(text, doc, review_dir, taken):
    """(review id, file number, request, verdict) of the per-document verdict holding a note.

    A per-document verdict is `<review id>.verdict.<n>.json`; its file entry
    carries the note. When several hold the same words, the folder of `doc`
    narrows them and each earlier note with those words claims the next one.
    """
    candidates = []
    for path in sorted(Path(review_dir).glob("*.verdict.*.json")):
        match = re.match(r"^(.+)\.verdict\.(\d+)\.json$", path.name)
        data = read_json(path)
        if not match or not isinstance(data, dict):
            continue
        for entry in data.get("files") or []:
            if isinstance(entry, dict) and str(entry.get("note") or "").strip() == text.strip():
                candidates.append((match.group(1), int(match.group(2)), data, str(entry.get("file", ""))))
    folder = str(doc).replace("\\", "/").rsplit("/", 1)[0] if "/" in str(doc) else ""
    narrowed = [c for c in candidates if folder and f"/{folder}/" in "/" + c[3].replace("\\", "/").lstrip("/")] or candidates
    for review_id, number, data, _ in narrowed:
        if (review_id, number) not in taken:
            taken.add((review_id, number))
            request = read_json(Path(review_dir) / f"{review_id}.request.json")
            return review_id, number, request if isinstance(request, dict) else {}, data
    return None


def option_passage(version, text):
    """The option line, or the section, of a choice page that a note sits under, else ""."""
    lines = version.splitlines()
    index = next((i for i, line in enumerate(lines) if text in line), None)
    if index is None:
        return ""
    if lines[index].lstrip().startswith("Your note on this section"):
        start = next((i for i in range(index, -1, -1) if lines[i].startswith("## ")), None)
        if start is None:
            return ""
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        body = [CHECKBOX.sub("- ", ln) for i, ln in enumerate(lines[start + 1 : end], start + 1) if i != index]
        return "\n".join([lines[start][3:].strip()] + [ln for ln in body if ln.strip()])
    for back in range(index - 1, -1, -1):
        if lines[back].startswith("#"):
            return ""
        if CHECKBOX.match(lines[back]):
            nested = [ln.strip() for ln in lines[back + 1 : index] if ln.strip()]
            return "\n".join([CHECKBOX.sub("", lines[back]).strip()] + nested)
    return ""


def choice_record(note, page, repo, requests):
    """The record of a note written under one idea of a choice page."""
    record = empty_record()
    found = run_git(repo, "log", "--reverse", "--format=%H%x09%s", "-S" + note["text"], "--", page)
    first = (found or "").splitlines()
    if not first:
        return record
    commit, _, subject = first[0].partition("\t")
    version = run_git(repo, "show", f"{commit}:{page}") or ""
    set_field(record, "passage", option_passage(version, note["text"]), FOUND)
    title, summary, confidence = document_info(version, FOUND)
    set_about(record, title, summary, confidence)
    reviews = []
    for request in requests:
        listed = {c for f in request_files(request) for c in path_candidates(f)}
        before = request.get("commit")
        earlier = before and not commit.startswith(before) and not before.startswith(commit)
        if page in listed and earlier and run_git(repo, "merge-base", "--is-ancestor", before, commit) is not None:
            reviews.append(request)
    if reviews:
        latest = max(reviews, key=lambda r: str(r.get("id", "")))
        set_field(record, "asked", gate_text(latest.get("title"), why_of(latest, page)), FOUND)
    else:
        parent = run_git(repo, "show", f"{commit}^:{page}") or ""
        callout = next((ln for ln in parent.splitlines() if ln.startswith("> You decide:")), "")
        set_field(record, "asked", callout[2:], PARTLY)
    set_field(record, "after", f'Your note was recorded in the project history: "{subject.strip()}".', FOUND)
    return record


def issue_record(note, issue_text):
    """The record of a note quoted in a comment of the issue thread."""
    record = empty_record()
    for block in re.split(r"(?m)^--\s*$", issue_text):
        if note["text"] not in block:
            continue
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", block) if note["text"] in p]
        first = next((ln.strip() for ln in block.splitlines() if ln.strip()), "")
        set_about(record, ISSUE_NAME, first, PARTLY)
        set_field(record, "passage", paragraphs[0] if paragraphs else "", PARTLY)
        break
    return record


def load_requests(review_dir):
    """Every parsed request of the review folder."""
    requests = []
    for path in sorted(Path(review_dir).glob("*.request.json")):
        data = read_json(path)
        if isinstance(data, dict):
            requests.append(data)
    return requests


def build_contexts(notes, review_dir, repo, issue_text="", pages=CHOICE_PAGES):
    """(pool, contexts): the notes with ids, and each note's record by id."""
    review_dir = Path(review_dir)
    requests = load_requests(review_dir)
    pool, contexts, taken = [], {}, set()
    for note in notes:
        note = dict(note)
        record = empty_record()
        source = note.get("src")
        if source == "verdict":
            request = read_json(review_dir / f"{note['id']}.request.json")
            verdict = read_json(review_dir / f"{note['id']}.verdict.json")
            if isinstance(request, dict) and isinstance(verdict, dict):
                record = verdict_record(note, request, verdict, repo)
        elif source == "verdict-partial":
            hit = find_partial(note["text"], note.get("doc", ""), review_dir, taken)
            if hit:
                review_id, number, request, verdict = hit
                note["id"] = f"{review_id}.{number}"
                record = verdict_record(note, request, verdict, repo)
        elif source in pages:
            record = choice_record(note, pages[source], repo, requests)
        elif source == "issue89":
            record = issue_record(note, issue_text)
        if not note.get("id"):
            note["id"] = f"unplaced-{note.get('n', len(pool) + 1)}"
        pool.append(note)
        contexts[note["id"]] = record
    return pool, contexts


def grade(record):
    """"full" when asked, about and passage are all known, "none" when asked and passage are not, else "partial"."""
    levels = record["confidence"]
    if levels["asked"] == NOT_FOUND and levels["passage"] == NOT_FOUND:
        return "none"
    if NOT_FOUND in (levels["asked"], levels["about"], levels["passage"]):
        return "partial"
    return "full"


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", default=str(DEFAULT_NOTES))
    parser.add_argument("--review-dir", default=str(DEFAULT_REVIEW_DIR))
    parser.add_argument("--issue", default=str(DEFAULT_ISSUE))
    parser.add_argument("--repo", default=str(REPO_ROOT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    out = check_out_dir(args.out)
    notes = json.loads(Path(args.notes).read_text(encoding="utf-8-sig"))
    issue = Path(args.issue)
    issue_text = issue.read_text(encoding="utf-8", errors="replace") if issue.is_file() else ""
    pool, contexts = build_contexts(notes, args.review_dir, args.repo, issue_text)
    out.mkdir(parents=True, exist_ok=True)
    (out / "contexts.json").write_text(json.dumps(contexts, indent=2), encoding="utf-8")
    (out / "pool.json").write_text(json.dumps(pool, indent=2), encoding="utf-8")
    tally = {"full": 0, "partial": 0, "none": 0}
    for record in contexts.values():
        tally[grade(record)] += 1
    print(f"{len(contexts)} notes: {tally['full']} full, {tally['partial']} partial, {tally['none']} none")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
