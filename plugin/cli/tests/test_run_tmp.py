"""A run of this module keeps its temporary files in a run folder.

`test_tmp_leak_guard.py` runs it under every form of `python -m unittest` and
checks that nothing is left behind. The folder it makes stays in place with a
read-only file inside, so an empty base after the run shows that the run
removed it.
"""

import os
import stat
import tempfile
import unittest
from pathlib import Path


class RunFolderTests(unittest.TestCase):
    def test_temporary_files_go_to_the_run_folder(self):
        run_folder = os.environ.get("COMPASS_TEST_RUN_TMP", "")
        self.assertTrue(run_folder, "no run folder is in force")
        self.assertEqual(Path(tempfile.gettempdir()), Path(run_folder))
        folder = Path(tempfile.mkdtemp(prefix="left-for-the-run-"))
        leftover = folder / "read-only"
        leftover.write_text("x", encoding="utf-8")
        os.chmod(leftover, stat.S_IREAD)
        self.assertEqual(folder.parent, Path(run_folder))


if __name__ == "__main__":
    unittest.main()
