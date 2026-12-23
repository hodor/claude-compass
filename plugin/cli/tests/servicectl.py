"""Starts the review service binary on a scratch Compass home and attaches a
project to it, for the tests and for a run by hand.

    python servicectl.py attach <vault> [--watch-release-seconds S] [--idle-release-seconds S]

`COMPASS_HOME` names a scratch folder, and `COMPASS_REVIEW_PORT` the first port
of the projects, whose search stays clear of OWNER_PORTS. A service is started
when the machine record names none that proves the machine secret, and the two
times go to a service this call starts. The call exits 0 once <vault> is
attached and its port proves the secret of its `serve.json`.
"""

import argparse
import hashlib
import os
import socket
import sys
import time
from pathlib import Path

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [TESTS, os.path.dirname(TESTS)]

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
# Imported beside this file: an import of the `tests` package makes the process
# a test run, which ends every process it leaves running, the service included.
import servicebin  # noqa: E402

# The ports of the review services of the machine itself.
OWNER_PORTS = range(8760, 8970)
MACHINE_RECORD = "review-service.json"
START_LOCK = "review-service.lock"
# The longest a start waits for the record of the service, and an attach for its answer.
START_SECONDS = 20
ANSWER_SECONDS = 30
START_TRIES = 3


def read_scratch():
    """`(Compass home, first project port)` from the environment. Ends the run
    when either is unset, the home is the user's own `~/.compass`, or a search
    from the port reaches OWNER_PORTS."""
    home = os.environ.get("COMPASS_HOME", "").strip()
    port = os.environ.get(reviewserve.PORT_VARIABLE, "").strip()
    if not home or not port.isdigit():
        sys.exit(f"servicectl: set COMPASS_HOME and {reviewserve.PORT_VARIABLE} to a scratch folder and port")
    first = int(port)
    if first < OWNER_PORTS.stop and first + reviewserve.PORT_TRIES > OWNER_PORTS.start:
        sys.exit(f"servicectl: a search from port {first} reaches the machine's own review ports")
    folder = Path(home).resolve()
    if folder == (Path.home() / ".compass").resolve():
        sys.exit("servicectl: COMPASS_HOME names the user's own Compass home")
    return folder, first


def read_running(home):
    """`{port, secret}` of the service the machine record names, when it proves
    the machine secret, else None."""
    record = reviewlib.read_json(home / MACHINE_RECORD)
    if record is None:
        return None
    pid, port, secret = record.get("pid"), record.get("port"), record.get("secret")
    if not (type(pid) is int and type(port) is int and isinstance(secret, str) and reviewpost.is_alive(pid)):
        return None
    info = {"pid": pid, "port": port, "secret": secret}
    return info if reviewserve.probe_service(info) else None


def copy_binary(home):
    """A copy of the host's build under `home`. On Windows the file of a running
    program cannot be replaced, so a service started from the cargo target
    folder would fail the next link there."""
    built = servicebin.build_host_binary()
    data = built.read_bytes()
    folder = home / "service-test" / hashlib.sha256(data).hexdigest()[:16]
    binary = folder / built.name
    if not binary.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        staged = folder / f"{built.name}.{os.getpid()}.tmp"
        staged.write_bytes(data)
        staged.chmod(0o755)
        os.replace(staged, binary)
    return binary


def find_free_port():
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        if port >= 10000 and port not in OWNER_PORTS:
            return port


def start_service(home, flags):
    """`{port, secret}` of a new service of `home`, as a process of its own with
    no input or output."""
    binary = copy_binary(home)
    for _ in range(START_TRIES):
        argv = [str(binary), "serve", "--home", str(home), "--port", str(find_free_port()), *flags]
        process = reviewserve.spawn_service(argv, cwd=str(home))
        deadline = time.monotonic() + START_SECONDS
        # A service that ends at once lost its main port to another program.
        while process.poll() is None:
            info = read_running(home)
            if info is not None and info["pid"] == process.pid:
                return info
            if time.monotonic() > deadline:
                process.kill()
                sys.exit(f"servicectl: the service wrote no record within {START_SECONDS} s")
            time.sleep(0.05)
    sys.exit(f"servicectl: the service ended at once, {START_TRIES} times")


def attach(vault, flags):
    home, _ = read_scratch()
    home.mkdir(parents=True, exist_ok=True)
    with reviewserve.hold_file_lock(home / START_LOCK, START_SECONDS * START_TRIES):
        info = read_running(home) or start_service(home, flags)
    challenge = reviewserve.ask_service_challenge(info)
    reply = challenge and reviewserve.post_call(info, "attach", {"vault": os.path.abspath(vault)}, challenge,
                                                ANSWER_SECONDS)
    if not reply or reply[0] != 200:
        sys.exit(f"servicectl: {vault} was not attached ({reply[0] if reply else 'no answer'})")
    served = reviewserve.read_info(vault)
    if served is None or not reviewserve.probe_service(served):
        sys.exit(f"servicectl: no service proves the secret of the serve.json of {vault}")


def main():
    parser = argparse.ArgumentParser(description="Start the review service and attach a project.")
    commands = parser.add_subparsers(dest="command", required=True)
    attaching = commands.add_parser("attach", help="attach the project of a .compass folder")
    attaching.add_argument("vault")
    attaching.add_argument("--watch-release-seconds", type=int)
    attaching.add_argument("--idle-release-seconds", type=int)
    args = parser.parse_args()
    flags = []
    for name in ("watch_release_seconds", "idle_release_seconds"):
        value = getattr(args, name)
        if value is not None:
            flags += ["--" + name.replace("_", "-"), str(value)]
    attach(args.vault, flags)


if __name__ == "__main__":
    main()
