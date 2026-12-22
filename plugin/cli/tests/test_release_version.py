"""The plugin manifest carries a release version above the last one that
shipped, so projects that self-update see a new version to take."""

import json
import re
import unittest
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[2] / ".claude-plugin" / "plugin.json"
LAST_SHIPPED = (0, 39, 12)


class ReleaseVersion(unittest.TestCase):
    def read_version(self):
        text = json.loads(MANIFEST.read_text(encoding="utf-8"))["version"]
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", text)
        self.assertIsNotNone(match, "version %r is not major.minor.patch" % text)
        return tuple(int(part) for part in match.groups())

    def test_version_is_above_the_last_shipped_release(self):
        self.assertGreater(self.read_version(), LAST_SHIPPED)

    def test_minor_number_moved_for_a_release_with_a_new_agent(self):
        major, minor, _ = self.read_version()
        self.assertGreater((major, minor), LAST_SHIPPED[:2])


if __name__ == "__main__":
    unittest.main()
