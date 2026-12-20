"""Warnings about words a review-page card shows without explaining them.

A reader meets a card holding only its own words. A code name on it (a
setting key, a command flag, a slash command, a file name, a name in
backticks, a joined name) is a word that reader was never taught, unless the
card says what it is. `find_code_names` finds the code names a text leaves
unexplained, `list_code_name_warnings` words them as warnings for a card, and
`list_shorthand_warnings` warns about capital-letter abbreviations a page
leaves unexplained. A warning never fails a page.

A code name counts as explained when the text names it as a word ("the word
guess"), or when a gloss follows it: a bracket, a clause ("X, the ..."), a
verb of definition ("X means"). A colon after a code name opens a settings
line (`review_editor: obsidian`) and explains nothing, so it never counts.
One explanation anywhere in the text covers every use of the same name.
"""

import re

SHORTHAND_ALLOWED = {
    "HTML", "CSS", "SVG", "PNG", "JSON", "URL", "ID", "OK", "API", "CLI",
    "PDF", "GIT", "JS",
}
SHORTHAND = re.compile(r"(?<![\w-])(?:[A-Z]{1,3}\d{1,3}|[A-Z]{2,6})(?![\w-])")

EXPLAINED_AFTER = re.compile(
    r"^[\"']?\s*(?:\(|,\s*(?:the|a|an|which|that|where|who|its)\b|"
    r"\s+(?:means|is|are|stands for|shows|holds|names|says)\b)", re.I)
MENTIONED_BEFORE = re.compile(
    r"(?:the words?|called|named|labelled)\s*[\"']?$", re.I)
CODE_SHAPES = [
    ("setting key or code name", re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b")),
    ("command flag", re.compile(r"(?<![\w-])--[a-z][\w-]*")),
    ("slash command", re.compile(r"/compass:[\w-]+")),
    ("file name", re.compile(r"(?<![\w/])[\w-]*(?:\.[\w-]+)*\.(?:md|json|py|"
                             r"js|html|ya?ml|css|txt|cards\.md)\b")),
    ("code in backticks", re.compile(r"`[^`]+`")),
    ("command line", re.compile(r"\b(?:git (?:log|diff|grep|show)|grep|"
                                r"pytest|node --test)\b")),
    ("joined name", re.compile(r"\b[a-z]+[A-Z][A-Za-z]*\b")),
]
QUOTED = re.compile(r"\"[^\"]+\"|\u201c[^\u201d]+\u201d")
QUOTED_WORDS_SKIPPED = 6
GUESS = re.compile(r"\[guess(?::([^\]]*))?\]", re.I)


def is_explained(text, start, end):
    """True when the text names the code name at `text[start:end]` as a word
    or follows it with a gloss. A colon after the name is not a gloss."""
    if MENTIONED_BEFORE.search(text[max(0, start - 30):start]):
        return True
    return bool(EXPLAINED_AFTER.match(text[end:end + 40]))


def find_code_names(text):
    """The code names `text` leaves unexplained, as `(kind, name)` pairs in
    order of first appearance, each name once. A quotation of six words or
    more is the human's own phrasing and holds none."""
    text = GUESS.sub(lambda m: m.group(1) or "", text)
    spoken = QUOTED.sub(
        lambda m: " " * len(m.group(0)) if len(m.group(0).split())
        >= QUOTED_WORDS_SKIPPED else m.group(0), text)
    cleared = set()
    for _, pattern in CODE_SHAPES:
        for match in pattern.finditer(spoken):
            if is_explained(spoken, match.start(), match.end()):
                cleared.add(match.group(0).lower())
    matches = [(match.start(), match.end(), kind, match.group(0))
               for kind, pattern in CODE_SHAPES
               for match in pattern.finditer(spoken)]
    found = []
    seen = set()
    for start, end, kind, name in sorted(matches):
        inside = any(s <= start and end <= e and (s, e) != (start, end)
                     for s, e, _, _ in matches)
        key = name.lower()
        if inside or key in cleared or key in seen:
            continue
        seen.add(key)
        found.append((kind, name))
    return found


def list_code_name_warnings(card_label, text):
    """One warning per unexplained code name on a card."""
    return ["card %s: the code name \"%s\" (%s) is not explained on the card. "
            "Say what it is in plain words, or leave it out"
            % (card_label, name, kind) for kind, name in find_code_names(text)]


def list_shorthand_warnings(text, abbr=()):
    """One warning per capital-letter abbreviation that nothing on the page
    explains: no bracket, "means", "stands for", colon or abbr tag beside
    it."""
    warnings = []
    seen = set()
    for match in SHORTHAND.finditer(text):
        token = match.group(0)
        if token in seen or token in SHORTHAND_ALLOWED or token in abbr:
            continue
        seen.add(token)
        escaped = re.escape(token)
        explained = re.search(
            r"%s\s*\(|\(\s*%s\s*\)|%s\s+(?:means|stands for|is short for"
            r"|is the)\b|%s\s*[:=]\s*\w" % ((escaped,) * 4), text)
        if not explained:
            warnings.append("shorthand \"%s\" has no explanation on the page"
                            % token)
    return warnings
