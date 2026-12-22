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


def test_every_file_the_skill_names_in_its_folder_exists():
    """Adversarial where: the skill names a file of its folder that was renamed or removed, so
    the agent that follows the pointer finds nothing."""
    names = set(re.findall(r"`([a-z][a-z-]*\.md)`", SKILL))
    assert names
    for name in sorted(names):
        assert (SKILL_DIR / name).is_file(), name


def test_every_file_and_command_the_guide_names_exists():
    """Adversarial where: the guide names a file or a script that was renamed, so the human
    edits the wrong place or runs a command that does not exist."""
    paths = re.findall(r"`(?:python )?((?:plugin|bench)/[\w./-]+\.(?:json|js|md|py))", GUIDE)
    assert paths
    for path in paths:
        assert (REPO / path).is_file(), path
    assert "python bench/compass-character/export_character.py --check" in GUIDE


def test_every_table_the_guide_names_is_in_draw_py():
    """Adversarial where: the recipe tables the guide points at are not in draw.py."""
    tables = re.findall(r"`([A-Z][A-Z_]+)`", GUIDE)
    assert tables
    for table in tables:
        assert hasattr(draw, table), table


def test_the_rule_that_turns_an_id_into_a_key_finds_a_real_entry_for_every_look():
    """Adversarial where: the id to key rule is wrong for a state whose id holds an underscore, so
    the human searches for an entry that does not exist."""
    source = (REPO / "bench" / "compass-character" / "draw.py").read_text(encoding="utf-8")
    for look in draw.STATE_LOOKS:
        kind, rest = look.split("_", 1)
        key = rest.replace("_", ".", 1)
        assert re.search(r'^%s_look\("%s"' % (kind, re.escape(key)), source, re.MULTILINE), look
