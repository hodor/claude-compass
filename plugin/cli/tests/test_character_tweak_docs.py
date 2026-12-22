"""The "Changing the character" guide of the web-review skill tells the human exactly which line
to edit and which command to run; each file, table and command it names exists."""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO / "plugin" / "skills" / "web-review"
SKILL = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
GUIDE = (SKILL_DIR / "changing-the-character.md").read_text(encoding="utf-8")
sys.path.insert(0, str(REPO / "bench" / "compass-character"))

import draw  # noqa: E402


def section():
    return GUIDE


def test_the_skill_points_to_the_guide():
    """Adversarial where: the guide exists but the skill never mentions it, so nobody finds it."""
    assert "`changing-the-character.md`" in SKILL


def test_the_section_names_the_words_file_the_looks_file_and_both_commands():
    """Adversarial where: the section names a file or command that was renamed, so the human
    edits the wrong place or runs a command that does not exist."""
    text = section()
    for path in ("plugin/obsidian/compass-review/machine.js", "bench/compass-character/draw.py",
                 "bench/compass-character/export_character.py", "plugin/obsidian/compass-review/character.js"):
        assert path in text, path
        assert (REPO / path).is_file(), path
    assert "python bench/compass-character/export_character.py --check" in text
    assert 'search for `"look": "<look id>"`' in text and "`\"message\"`" in text


def test_the_section_names_the_tables_and_the_hover_id():
    """Adversarial where: the recipe tables the section points at are not in draw.py, or the
    section does not say the hover title is the look id."""
    text = section()
    for table in ("EYES", "MOUTHS", "ARMS", "RIMS", "MARKS", "TONES", "STATE_MOVES", "EVENT_MOVES"):
        assert "`%s`" % table in text and hasattr(draw, table), table
    assert "Hover over the character" in text and "state_send_working" in text


def test_the_rule_that_turns_an_id_into_a_key_finds_a_real_entry_for_every_look():
    """Adversarial where: the id to key rule is wrong for a state whose id holds an underscore, so
    the human searches for an entry that does not exist."""
    source = (REPO / "bench" / "compass-character" / "draw.py").read_text(encoding="utf-8")
    for look in draw.STATE_LOOKS:
        kind, rest = look.split("_", 1)
        key = rest.replace("_", ".", 1)
        assert re.search(r'^%s_look\("%s"' % (kind, re.escape(key)), source, re.MULTILINE), look
