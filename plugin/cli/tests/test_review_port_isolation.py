"""The first port a review service tries, and the suite's isolation from the
machine's own review service.

`reviewserve.default_port()` reads `COMPASS_REVIEW_PORT` and falls back to
8770; every place that starts a service without an explicit `--port` uses it.
The suite sets the variable to a scratch port, so a test that reaches a real
start never searches from the port a running review service holds.

Adversarial themes: a malformed or out-of-range variable taken as a port, a
start path that still reads the constant, a `compass review` child process
that does not inherit the scratch port, and the suite running on 8770.
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

CLI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI_DIR))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests import conftest  # noqa: E402


class DefaultPort(unittest.TestCase):
    def port_with(self, value):
        env = {k: v for k, v in os.environ.items() if k != reviewserve.PORT_VARIABLE}
        if value is not None:
            env[reviewserve.PORT_VARIABLE] = value
        with mock.patch.dict(os.environ, env, clear=True):
            return reviewserve.default_port()

    def test_unset_falls_back_to_8770(self):
        self.assertEqual(self.port_with(None), 8770)
        self.assertEqual(reviewserve.DEFAULT_PORT, 8770)

    def test_a_valid_port_is_taken(self):
        self.assertEqual(self.port_with("41234"), 41234)
        self.assertEqual(self.port_with(" 1 "), 1)
        self.assertEqual(self.port_with("65535"), 65535)

    def test_a_malformed_or_out_of_range_value_falls_back(self):
        for value in ("", "0", "65536", "-5", "abc", "8771x", "1e4", "99999999999"):
            with self.subTest(value=value):
                self.assertEqual(self.port_with(value), 8770)

    def test_a_service_with_no_port_searches_from_the_variable(self):
        with mock.patch.dict(os.environ, {reviewserve.PORT_VARIABLE: "41234"}):
            service = reviewserve.Service(Path(conftest.SCRATCH_HOME) / ".compass")
        self.assertEqual(service.port, 41234)
        self.assertEqual(reviewserve.Service(Path("x"), port=0).port, 0)

    def test_web_starts_search_from_the_variable(self):
        seen = []

        def start(vault, port):
            seen.append(port)
            return None

        with mock.patch.dict(os.environ, {reviewserve.PORT_VARIABLE: "41234"}), \
                mock.patch.object(reviewserve, "start_detached", start):
            web.prepare(Path(conftest.SCRATCH_HOME) / ".compass")
        self.assertEqual(seen, [41234])


class SuiteIsolation(unittest.TestCase):
    def test_the_suite_searches_from_a_scratch_port_clear_of_8770(self):
        port = int(os.environ[reviewserve.PORT_VARIABLE])
        self.assertEqual(port, conftest.SCRATCH_PORT)
        self.assertEqual(reviewserve.default_port(), port)
        searched = range(port, port + reviewserve.PORT_TRIES)
        self.assertFalse(set(searched) & set(conftest.OWNER_PORTS))

    def test_the_suite_uses_a_scratch_compass_home(self):
        home = Path(os.environ["COMPASS_HOME"])
        self.assertEqual(home, conftest.SCRATCH_HOME)
        self.assertNotEqual(home.resolve(), (Path.home() / ".compass").resolve())

    def test_a_compass_child_inherits_the_scratch_port(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import reviewserve; "
                "print(reviewserve.default_port())")
        out = subprocess.run([sys.executable, "-c", code, str(CLI_DIR)], capture_output=True, text=True,
                             timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(out.stdout.strip(), str(conftest.SCRATCH_PORT), out.stderr)


class OwnerPortGuard(unittest.TestCase):
    def test_a_start_on_the_machine_review_range_is_flagged(self):
        """Adversarial where: the guard misses 8770, the ports searched above
        it, or a port given as an int."""
        for port in (8770, "8770", 8771, 8969):
            with self.subTest(port=port):
                self.assertTrue(conftest.asks_owner_port(
                    [sys.executable, "compass", "review", "--serve", "--port", port]))

    def test_a_scratch_port_and_other_commands_pass(self):
        self.assertFalse(conftest.asks_owner_port(["py", "compass", "review", "--serve", "--port", "8970"]))
        self.assertFalse(conftest.asks_owner_port(["py", "compass", "review", "--serve", "--port", "8769"]))
        self.assertFalse(conftest.asks_owner_port(["py", "compass", "review", "--port", "8770"]))
        self.assertFalse(conftest.asks_owner_port(["py", "compass", "review", "--serve", "--port"]))



def test_the_guarded_spawn_refuses_before_any_process_starts(no_owner_review_port):
    """Adversarial where: the guard only records the start, so the service
    process still binds beside the machine's own one."""
    started = []
    with mock.patch("subprocess.Popen", side_effect=lambda *a, **k: started.append(a)):
        try:
            reviewserve.spawn_service([sys.executable, "compass", "review", "--serve", "--port", "8770"])
        except RuntimeError:
            pass
        else:
            raise AssertionError("the guard let the start through")
    assert started == []
    assert no_owner_review_port == ["review --serve --port 8770"]
    no_owner_review_port.clear()


if __name__ == "__main__":
    unittest.main()
