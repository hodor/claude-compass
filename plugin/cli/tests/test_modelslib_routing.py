"""Tests for the `routing:` block in `.compass/meta/models.yaml`.

The routing policy is read by `routinglib`; the model policy parser must accept
the block as a known top-level key and skip its indented lines silently, or
every `compass models`, `resolve-model` and `apply-models` run warns about a
key the project was told to write.
"""

import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import modelslib  # noqa: E402

ROUTING = (
    "routing:\n"
    "  order: [deepseek, claude]\n"
    "  enabled:\n"
    "    - deepseek\n"
    "    - claude\n"
)


def set_env(test_case, name, value):
    old = os.environ.get(name)
    os.environ[name] = value
    test_case.addCleanup(
        lambda: os.environ.__setitem__(name, old) if old is not None
        else os.environ.pop(name, None))


def clear_model_env(test_case):
    saved = {key: value for key, value in os.environ.items()
             if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))}
    for key in saved:
        os.environ.pop(key)

    def restore():
        for key in [key for key in os.environ
                    if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))]:
            os.environ.pop(key)
        os.environ.update(saved)

    test_case.addCleanup(restore)


def make_project(test_case, text=ROUTING):
    tmp = Path(tempfile.mkdtemp())
    test_case.addCleanup(shutil.rmtree, tmp, True)
    vault = tmp / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "meta" / "models.yaml").write_text(text, encoding="utf-8")
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(tmp))
    clear_model_env(test_case)
    return tmp, vault


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def routing_warnings(warnings):
    return [warning for warning in warnings if "routing" in warning.lower()]


class ParseTests(unittest.TestCase):
    def test_a_routing_block_is_known_and_skipped_silently(self):
        """Adversarial where: the block is reported as an unknown top-level
        key and each of its lines as text outside a known section."""
        text = ROUTING + "agents:\n  vault-locator: sonnet\n"
        config, warnings = modelslib.parse_models_yaml(text)
        self.assertEqual(routing_warnings(warnings), [])
        self.assertEqual(config["agents"], {"vault-locator": {"model": "sonnet"}})

    def test_a_routing_only_file_warns_about_nothing(self):
        """Adversarial where: a project whose models.yaml holds only the
        routing block still pays a warning per line."""
        config, warnings = modelslib.parse_models_yaml(ROUTING)
        self.assertEqual(warnings, [])
        self.assertEqual(config, modelslib.empty_config())

    def test_an_unknown_key_after_a_routing_block_is_still_warned(self):
        """Adversarial where: the routing state hides a genuinely unknown key
        that follows the block."""
        _, warnings = modelslib.parse_models_yaml(ROUTING + "profiles:\n  x: y\n")
        self.assertTrue(any("profiles" in warning for warning in warnings))


class LoadTests(unittest.TestCase):
    def _vault(self, text=ROUTING):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        root = tmp / ".compass"
        (root / "meta").mkdir(parents=True)
        (root / "meta" / "models.yaml").write_text(text, encoding="utf-8")
        return root

    def test_load_project_config_reports_no_routing_warning(self):
        """Adversarial where: the warning reaches `apply-models` through the
        project loader even though the parser was fixed."""
        _config, warnings = modelslib.load_project_config(self._vault())
        self.assertEqual(routing_warnings(warnings), [])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_compass_models_warns_not_about_routing(self):
        """Adversarial where: `compass models` warns on every run in a project
        that added the routing block."""
        code, out, err = run_cli(["models"])
        self.assertEqual(code, 0, err)
        self.assertIn("agent", out)
        self.assertEqual(routing_warnings(err.splitlines()), [])

    def test_resolve_model_warns_not_about_routing(self):
        """Adversarial where: `compass resolve-model` warns on every run in a
        project that added the routing block."""
        code, out, err = run_cli(["resolve-model", "builder"])
        self.assertEqual(code, 0, err)
        self.assertEqual(routing_warnings(err.splitlines()), [])


if __name__ == "__main__":
    unittest.main()
