"""A `<page stem>.cards.md` card file sits beside its record in the vault and
is page data: artifact scans and link resolution never list it.

Adversarial where: a scan that lists the card file makes `compass validate`
report a missing `type` and `status` for every built page.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vaultlib  # noqa: E402

RECORD = ("---\ntitle: A plan\ntype: plan\nstatus: draft\n---\n\nBody.\n")
CARD_FILE = "---\nrecord: .compass/plans/PLAN-001-a.md\ntitle: A\nround: 1\n---\n"


def make_vault(root):
    plans = Path(root) / "plans"
    plans.mkdir(parents=True)
    (plans / "PLAN-001-a.md").write_text(RECORD, encoding="utf-8")
    (plans / "PLAN-001-a.cards.md").write_text(CARD_FILE, encoding="utf-8")
    return Path(root)


class CardFileVaultTest(unittest.TestCase):
    def test_artifact_scan_and_link_resolution_skip_the_card_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = make_vault(tmp)
            listed = [p.name for p in vaultlib.all_markdown_files(vault)]
            self.assertEqual(listed, ["PLAN-001-a.md"])
            found = vaultlib.scan_artifacts(vault)
            self.assertNotIn("cards", " ".join(str(r) for r in found))


if __name__ == "__main__":
    unittest.main()
