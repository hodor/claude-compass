"""Text contracts for byte-safe Fountain editing, vault navigation and the
setup and update guidance that installs Fountain.

Adversarial cases include formatting that changes screenplay meaning, checking
against a CRLF baseline, misleading link behavior, and a pointer outside the
Obsidian link table. Related instructions must occur together, so isolated
syntax examples cannot satisfy the editing rules. The install guidance must
keep the Fountain WARN the human clears apart from the one that needs a
printed repair, and Obsidian's reload apart from the live agent refresh.
"""

import re
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
FOUNTAIN = REPO / "plugin" / "skills" / "fountain" / "SKILL.md"
OBSIDIAN = REPO / "plugin" / "skills" / "obsidian" / "SKILL.md"
SETUP = REPO / "plugin" / "skills" / "setup" / "SKILL.md"
VERIFY = REPO / "plugin" / "skills" / "setup" / "verify.md"
UPDATE = REPO / "plugin" / "skills" / "update" / "SKILL.md"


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


def read_section(text, heading):
    """The lines from the `###` heading starting with `heading` to the next
    heading of the same or a higher level."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"### {heading}"))
    end = next(
        (i for i in range(start + 1, len(lines)) if re.match(r"#{1,3} ", lines[i])),
        len(lines),
    )
    return "\n".join(lines[start:end])


def find_block_indexes(text, *patterns):
    """Indexes of the paragraphs in which every pattern matches."""
    return [
        index
        for index, block in enumerate(blocks(text))
        if all(re.search(pattern, block) for pattern in patterns)
    ]


class FountainInstallGuidanceTest(unittest.TestCase):
    """Setup, its verification side file and update describe how Fountain
    reaches a project and which `obsidian fountain` WARN needs the human."""

    def setUp(self):
        self.setup = read(SETUP)
        self.verify = read(VERIFY)
        self.update = read(UPDATE)
        self.choice = read_section(self.setup, "4b.")

    def test_setup_installs_bundled_plugins_after_the_editor_choice_and_before_doctor(self):
        editor = re.search(r"compass review --editor <answer>", self.choice)
        install = re.search(r"compass review --install --selected", self.choice)
        self.assertIsNotNone(editor, "step 4b must run the editor choice command")
        self.assertIsNotNone(install, "step 4b must run the selected install")
        self.assertLess(editor.start(), install.start(), "the install follows the editor choice")
        self.assertNotRegex(
            self.choice.replace("--install --selected", ""),
            r"compass review --install\b",
            "a bare install would add the VS Code and Cursor extensions for every editor",
        )
        self.assertGreater(
            self.setup.index("### 5."), self.setup.index(install.group(0)),
            "the install must run before doctor verifies the result",
        )
        self.assertTrue(
            has_block(
                self.choice, r"fountain", r"obsidian vault", r"even when|whichever|whatever|regardless",
                r"browser|vs code|cursor|another editor|other editor",
            ),
            "the step must say a vault gets Fountain whichever editor opens reviews",
        )

    def test_setup_names_the_trust_step_the_automatic_reload_and_the_fallback(self):
        self.assertTrue(
            has_block(
                self.choice, r"first", r"open", r"trust", r"fountain|plugins?",
                r"trust author and enable plugins|community plugins",
            ),
            "the first-open trust step must be named",
        )
        self.assertTrue(
            has_block(
                self.choice, r"automatic", r"reload", r"obsidian",
                r"before|first|without", r"plugin switch|switch",
            ),
            "the automatic app reload and its place before any plugin switch must be named",
        )
        self.assertTrue(
            has_block(
                self.choice, r"compass review is off|restricted mode|reload is unavailable",
                r"reload app without saving", r"before", r"plugin switch",
                r"settings\s*(?:>|\u2192|->)\s*community plugins", r"fountain",
            ),
            "the fallback sequence must carry the reload command, its order and the switch",
        )
        self.assertTrue(
            has_block(self.choice, r"human", r"as it is|as printed|as the command prints|unchanged"),
            "the printed steps go to the human as they are",
        )

    def test_verify_separates_warns_the_human_clears_from_warns_that_need_a_repair(self):
        human = find_block_indexes(
            self.verify, r"`obsidian fountain`", r"warn", r"only the human|only him|human",
            r"off|pending|reload|trust", r"relay|give|as it is|as they are|as printed",
        )
        repair = find_block_indexes(
            self.verify, r"`obsidian fountain`", r"warn", r"missing|incomplete",
            r"unreadable", r"conflict|owner", r"repair|fix", r"printed",
        )
        self.assertTrue(human, "verify.md must name the Fountain WARN the human clears")
        self.assertTrue(repair, "verify.md must name the Fountain WARN that needs the printed repair")
        self.assertTrue(
            any(h != r for h in human for r in repair),
            "the two kinds of WARN must not share one paragraph",
        )

    def test_verify_distinguishes_live_agent_refresh_from_obsidian_reload(self):
        self.assertTrue(
            has_block(
                self.verify, r"agents?", r"hooks?", r"live|hot", r"obsidian",
                r"reload", r"separate|different|not the same|apart|distinct|only",
            ),
            "verify.md must separate the live agent and hook refresh from Obsidian's reload",
        )

    def test_update_hands_fountain_human_steps_over_like_the_review_row(self):
        report = read_section(self.update, "7.")
        self.assertTrue(
            has_block(
                report, r"`obsidian review`", r"`obsidian fountain`", r"warn",
                r"only (?:the human|him)|lets only", r"relay", r"as they are",
            ),
            "an obsidian fountain WARN the human clears is relayed like the review row",
        )

    def test_update_does_not_present_a_fountain_repair_as_a_human_step(self):
        report = read_section(self.update, "7.")
        self.assertTrue(
            has_block(
                report, r"`obsidian fountain`", r"missing|incomplete", r"unreadable",
                r"conflict|owner", r"fix command|printed|repair", r"name the failing check",
            ),
            "missing files, unreadable settings and extension conflicts are named with the printed repair",
        )

    def test_update_restart_wording_separates_live_refresh_from_obsidian_reload(self):
        text = read_section(self.update, "8.")
        self.assertTrue(
            has_block(text, r"hooks?", r"agents?", r"live|hot", r"without restart"),
            "the live agent and hook refresh stays described",
        )
        self.assertTrue(
            has_block(
                text, r"obsidian", r"app reload|reload (?:the )?app|reloads? obsidian",
                r"automatic", r"separate|different|not the same|apart|distinct|only",
                r"reload app without saving",
            ),
            "Obsidian's reload is a separate step with its own fallback",
        )
        self.assertNotRegex(
            re.search(r"### 8\.[^\n]*", self.update).group(0).lower(),
            r"nothing to restart",
            "a heading that says nothing restarts hides Obsidian's reload",
        )

    def test_guidance_uses_no_long_dashes(self):
        for name, text in (("setup", self.setup), ("verify", self.verify), ("update", self.update)):
            for character in (chr(0x2013), chr(0x2014)):
                with self.subTest(file=name, character=hex(ord(character))):
                    self.assertNotIn(character, text)


if __name__ == "__main__":
    unittest.main()
