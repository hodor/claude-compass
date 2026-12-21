"""Text contracts for byte-safe Fountain editing and vault navigation.

Adversarial cases include formatting that changes screenplay meaning, checking
against a CRLF baseline, misleading link behavior, and a pointer outside the
Obsidian link table. Related instructions must occur together, so isolated
syntax examples cannot satisfy the editing rules.
"""

import re
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
FOUNTAIN = REPO / "plugin" / "skills" / "fountain" / "SKILL.md"
OBSIDIAN = REPO / "plugin" / "skills" / "obsidian" / "SKILL.md"


def read(path):
    assert path.is_file(), f"Required skill is missing: {path}"
    return path.read_text(encoding="utf-8")


def blocks(text):
    """Paragraphs with normalized whitespace and case, retaining syntax."""
    return [
        re.sub(r"\s+", " ", block).lower()
        for block in re.split(r"\n\s*\n", text)
        if block.strip()
    ]


def has_block(text, *patterns):
    return any(
        all(re.search(pattern, block) for pattern in patterns)
        for block in blocks(text)
    )


class FountainSkillTextTest(unittest.TestCase):
    def setUp(self):
        self.text = read(FOUNTAIN)

    def check_block(self, message, *patterns):
        self.assertTrue(has_block(self.text, *patterns), message)

    def test_description_loads_before_all_three_script_operations(self):
        header = re.match(r"\A---\n(.*?)\n---(?:\n|$)", self.text, re.S)
        self.assertIsNotNone(header, "the skill needs loader frontmatter")
        self.assertRegex(header.group(1), r"(?m)^name:\s*fountain\s*$")
        description = re.search(
            r"(?m)^description:([^\n]*(?:\n[ \t]+[^\n]*)*)", header.group(1)
        )
        self.assertIsNotNone(description, "the loader needs a description")
        trigger = description.group(1).lower()
        for pattern in (r"before", r"read", r"writ", r"edit", r"\.fountain"):
            with self.subTest(trigger=pattern):
                self.assertRegex(trigger, pattern)

    def test_skill_fits_word_budget_and_uses_allowed_punctuation(self):
        text = read(FOUNTAIN)
        self.assertLessEqual(len(text.split()), 800)
        for character in (chr(0x2013), chr(0x2014)):
            self.assertNotIn(character, text)

    def test_optional_title_page_stays_first_without_yaml(self):
        self.check_block(
            "an optional title page must stay first and end at a blank line",
            r"title[- ]page", r"when present|if present|optional|if.*has",
            r"first|beginning|start", r"blank line", r"end",
        )
        self.check_block(
            "scripts must forbid YAML properties, despite the skill's own header",
            r"script|\.fountain", r"yaml", r"no\b|never|do not|without",
        )
        self.check_block(
            "title-page keys and continuation indentation must be constrained",
            r"known|supported|recognized", r"key", r"title:", r"author:",
            r"continu", r"at least (?:three|3)|(?:three|3)\+|(?:three|3) or more",
            r"spaces?", r"tab",
        )

    def test_whitespace_and_characters_cannot_be_normalized(self):
        self.check_block(
            "line breaks, blank lines and two-space lines need preservation",
            r"preserve|keep|retain", r"line breaks?", r"blank lines?",
            r"two[- ]space|two spaces|2[- ]space|2 spaces",
        )
        self.check_block(
            "two-space lines must be protected from trailing-whitespace stripping",
            r"two[- ]space|two spaces|2[- ]space|2 spaces",
            r"strip|trim", r"whitespace|spaces",
        )
        self.check_block(
            "typographic substitution must not rewrite screenplay characters",
            r"typograph|smart quotes", r"no\b|never|do not|without|avoid",
            r"character|substitut|replac",
        )

    def test_uppercase_action_cannot_accidentally_become_a_cue(self):
        self.check_block(
            "cues need both the preceding blank and following dialogue",
            r"uppercase|upper-case|all caps", r"cue", r"blank line",
            r"before|preced", r"after|follow", r"dialogue",
        )
        self.check_block(
            "forced action must be explained beside its marker",
            r"!", r"force", r"action",
        )
        self.check_block(
            "dual-dialogue caret must stay at the cue's end",
            r"\^", r"dual", r"cue", r"end",
        )

    def test_scene_heading_prefixes_forcing_and_numbers_stay_intact(self):
        heading_patterns = [
            r"scene", r"heading", r"preserve|keep|retain",
            r"\bint\b", r"\bext\b", r"\best\b", r"int\./ext",
            r"int/ext", r"i/e", r"period|dot|`\.`", r"space",
        ]
        self.check_block("all recognized scene-heading prefixes are needed", *heading_patterns)
        self.check_block(
            "forced scene headings and existing scene numbers need explicit rules",
            r"force", r"heading", r"`\.`|dot|period",
            r"scene number", r"#[\w]+#",
        )

    def test_transitions_centering_sections_synopses_and_underline_keep_meaning(self):
        for label, patterns in (
            ("transition suffix", (r"transition", r"end", r"to:")),
            ("forced transition", (r"transition", r">", r"without|no\b|lacks", r"<")),
            ("centering", (r"center", r">[^<>\n]+<")),
            ("section", (r"section", r"#")),
            ("synopsis", (r"synops", r"=")),
            ("underline", (r"_[^_\n]+_", r"underline", r"never|not", r"italic")),
        ):
            with self.subTest(syntax=label):
                self.check_block(f"missing {label} meaning", *patterns)

    def test_notes_and_boneyards_cannot_swallow_or_expose_script_text(self):
        self.check_block(
            "Fountain notes must remain on one line",
            r"notes?", r"one line|single[- ]line",
        )
        self.check_block(
            "boneyards need closed delimiters and an unclosed-block warning",
            r"boneyard", r"/\*", r"\*/", r"clos",
            r"swallow|rest of|remainder",
        )
        self.check_block(
            "new nested boneyards are forbidden while existing text is retained",
            r"nested|nesting", r"avoid|do not|never", r"add|creat|introduc",
            r"existing", r"preserve|retain|keep",
        )

    def test_lf_conversion_is_separate_from_scene_edit_and_preserves_bytes(self):
        self.check_block("scripts require LF", r"\blf\b", r"use|keep", r"script")
        self.check_block(
            "CRLF conversion must be separated from a scene edit",
            r"crlf", r"\blf\b", r"convert|conversion|normaliz",
            r"separat", r"scene edit",
        )
        self.check_block(
            "conversion must retain BOM and final-newline state",
            r"crlf", r"preserve|retain|keep", r"\bbom\b|byte-order mark",
            r"final[- ]newline", r"state|presence|absence",
        )
        self.check_block(
            "LF baseline must be established before the scene edit",
            r"\blf\b", r"baseline", r"before", r"scene edit",
        )

    def test_ordinary_save_preservation_is_not_extended_to_linked_note_renames(self):
        self.check_block(
            "ordinary saves preserve BOM and final-newline state",
            r"ordinary|normal", r"save", r"preserve|retain|keep",
            r"\bbom\b|byte-order mark", r"final[- ]newline",
        )
        self.check_block(
            "linked-note renames can remove a script BOM and need diff inspection",
            r"renam", r"note", r"\bbom\b|byte-order mark",
            r"drop|remov|strip|lose", r"diff", r"inspect|review|check",
        )

    def test_scene_numbering_is_disabled_for_text_only_edits(self):
        self.check_block(
            "BetterFountain's save setting must be off and its effect explained",
            r"fountain\.general\.numberscenesonsave", r"off|false",
            r"text[- ]only", r"scene numbers?", r"append|add",
        )

    def test_links_distinguish_scripts_notes_aliases_and_read_only_navigation(self):
        self.check_block(
            "notes must link to scripts with the extension",
            r"notes?", r"extension", r"\[\[[^\]\n]+\.fountain\]\]",
        )
        self.check_block(
            "outward links and their alias form require read-only navigation",
            r"\[\[>[^|\]\n]+\]\]", r"\[\[>[^\]\n]+\|[^\]\n]+\]\]",
            r"read[- ]only", r"follow|click|open",
        )
        self.check_block(
            "plain double brackets inside scripts mean a Fountain note",
            r"plain", r"\[\[(?!>)[^\]\n]+\]\]", r"note",
        )

    def test_link_creation_and_embed_caveats_require_explicit_script_creation(self):
        for label, patterns in (
            ("bare link", (r"bare", r"creat", r"\.md", r"stray|empty")),
            ("embed", (r"embed|!\[\[", r"file card")),
            ("missing script", (r"missing", r"empty", r"script", r"markdown editor")),
            ("explicit creation", (r"creat", r"scripts?", r"explicit")),
        ):
            with self.subTest(caveat=label):
                self.check_block(f"missing {label} guidance", *patterns)

    def test_links_keep_index_direction_and_rename_behavior_distinct(self):
        self.check_block(
            "inbound backlinks and attachment graph nodes work",
            r"inbound|incoming", r"backlinks?", r"attachments?", r"graph", r"nodes?",
        )
        self.check_block(
            "outbound script links remain outside Obsidian's index",
            r"outbound|outgoing", r"index", r"outside|unindexed|not indexed|never",
        )
        self.check_block(
            "note renames rewrite script links",
            r"note", r"renam", r"rewrit|updat", r"script links?",
        )
        self.check_block(
            "script renames require accepting Obsidian's link-update prompt",
            r"script", r"renam", r"accept", r"prompt", r"link",
        )

    def test_open_editor_reload_does_not_require_closing_either_editor(self):
        self.check_block(
            "edits are allowed with the script open in both editors and reload",
            r"edit", r"open", r"obsidian", r"vs code|betterfountain",
            r"reload|without reopening|without.*reopen",
        )
        self.assertNotRegex(
            self.text.lower(), r"(?:only edit|edit only).{0,60}(?:closed|close both)"
        )

    def test_checker_commands_use_the_established_lf_baseline(self):
        commands = re.findall(r"compass code -c \"from compassapi import fountain;[^`\n]*", self.text)
        self.assertTrue(
            any(re.search(r"fountain\.report\('[^']+', rev='HEAD'\)", command) for command in commands),
            "show a concrete file argument and explicit HEAD command",
        )
        self.assertTrue(
            any(re.search(r"fountain\.report\('[^']+', before='[^']+'\)", command) for command in commands),
            "show a file argument and a saved before path",
        )
        self.check_block(
            "HEAD is safe only when it matches the established LF baseline",
            r"head", r"only", r"match|same", r"\blf\b", r"baseline",
        )
        self.check_block(
            "otherwise use an LF snapshot saved before the scene edit",
            r"`before`", r"otherwise|else|missing|untracked|crlf",
            r"\blf\b", r"snapshot|cop[yi]", r"before", r"scene edit",
        )
        self.check_block(
            "the checker is required after every edit",
            r"fountain check", r"after", r"every|each", r"edit",
        )

    def test_diff_inspection_covers_parser_dependent_action_and_cue_changes(self):
        self.check_block(
            "diff review must cover parser-dependent changes the check cannot catch",
            r"diff", r"inspect|review|check", r"parser", r"action", r"cue",
            r"cannot|can't|does not|doesn't",
        )

    def test_preview_differences_preserve_existing_text(self):
        for label, patterns in (
            ("title page", (r"title[- ]page", r"source|keys", r"format|values")),
            ("nested boneyards", (r"nested|nesting", r"boneyard", r"betterfountain", r"hid", r"fountain", r"show|expos")),
            ("notes and links", (r"notes?", r"links?", r"betterfountain", r"hid", r"fountain", r"show|display")),
            ("snippets", (r"snippets", r"case|capital|uppercase|heading")),
            ("scene numbers", (r"scene numbers?", r"fountain", r"show|print|display", r"betterfountain", r"hid|omit|no\b|not\b")),
        ):
            with self.subTest(preview=label):
                self.check_block(f"missing {label} preview difference", *patterns)


class ObsidianFountainPointerTest(unittest.TestCase):
    def test_exactly_one_wikilink_table_row_directs_script_work_to_fountain_skill(self):
        text = read(OBSIDIAN)
        section = re.search(r"(?ms)^## Wikilinks\s*\n(.*?)(?=^## |\Z)", text)
        self.assertIsNotNone(section, "Obsidian must retain its Wikilinks section")
        rows = [line for line in section.group(1).splitlines() if line.startswith("|")]
        fountain_rows = [line for line in rows if ".fountain" in line]
        self.assertEqual(len(fountain_rows), 1, "one link-table row must route screenplay work")
        row = fountain_rows[0].lower()
        self.assertRegex(row, r"\[\[[^\]\n]+\.fountain\]\]")
        self.assertRegex(row, r"skill|/compass:fountain")
        self.assertRegex(row, r"read|writ|edit|script work")
        for character in (chr(0x2013), chr(0x2014)):
            self.assertNotIn(character, row)


if __name__ == "__main__":
    unittest.main()
