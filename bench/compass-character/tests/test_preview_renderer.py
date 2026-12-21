"""Runs the node tests of the preview renderer (`test_preview_character.js`)
against a preview file written by `export_character.py --out`.

Adversarial themes: a renderer that breaks only on a look the shipped file
never drew; a preview written by an older exporter; a missing node program,
which skips the run instead of passing it unseen.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
DRAW_DIR = TESTS_DIR.parent
if str(DRAW_DIR) not in sys.path:
    sys.path.insert(0, str(DRAW_DIR))

import export_character  # noqa: E402

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_preview_renderer_passes_its_node_tests(tmp_path):
    out = tmp_path / "character-preview.js"
    assert export_character.main(["--out", str(out)]) == 0
    env = {k: v for k, v in os.environ.items()}
    env["PREVIEW_JS"] = str(out)
    env["COMPASS_NO_LAUNCH"] = "1"
    done = subprocess.run(
        [NODE, "--test", str(TESTS_DIR / "test_preview_character.js")],
        capture_output=True, env=env, timeout=300)
    text = (done.stdout + done.stderr).decode("utf-8", errors="replace")
    assert done.returncode == 0, text[-4000:]
