#!/usr/bin/env python3
r"""Builds the review service binary `compass-review-service`.

    python plugin/service/build.py --host   the binary for this system
    python plugin/service/build.py --all    the five systems' binaries, on Windows
    python plugin/service/build.py --all --ship
                                            and writes them into `bin/`
    python plugin/service/build.py --tests linux
                                            the Linux x64 test binary of
                                            `tests/watch.rs`, for a run under WSL

Each binary's whole path is printed with its size and SHA-256, and the target
triple is a folder of that path. `--tests linux` prints the whole path of the
test binary alone; the service binary it drives is in the folder above its own.
The commit and commit time of this checkout, and for uncommitted sources the
time of their newest edit, are compiled in. `--stamp COMMIT:TIME[:EDITED]`
compiles in that code stamp instead, for a test of what tells two copies apart:
COMMIT is 40 hex digits, TIME and EDITED are seconds since the epoch. `bin/`
takes no such build.

`bin/` holds the builds the plugin carries: `<target>/<binary>` for each system
and `manifest.json`, which gives each target's file, size, SHA-256, protocol
number and code stamp. The Linux and macOS binaries have the executable mode in
git's index.

A macOS binary links the CoreServices and CoreFoundation frameworks. A build on
a Mac uses the system's own; a build elsewhere links the stubs under
`macos-stubs/`, which name each framework's install path and the symbols the
binary imports. A macOS binary runs on macOS 11.0 and later.

A service binary of `--host` or `--all` names no folder of the machine that
built it: the compiler writes the
checkout, the cargo home, the target folder and the toolchain under short names,
and a build whose binary still holds one of them, the home folder, the user's
name or a `Users` path fails.

On Windows the cargo home, the zig caches, a venv with `cargo-zigbuild` and
`ziglang` for the cross links, and one target folder per checkout are under
`D:\compass\service-build`, or under `target/` here on a machine with no D:.
Elsewhere cargo keeps its own home and builds into `target/`.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

SERVICE = Path(__file__).resolve().parent
SHIPPED = "bin"
REPO = SERVICE.parents[1]
NAME = "compass-review-service"

WINDOWS = "x86_64-pc-windows-msvc"
LINUX_X64 = "x86_64-unknown-linux-musl"
LINUX_ARM = "aarch64-unknown-linux-musl"
MACOS_X64 = "x86_64-apple-darwin"
MACOS_ARM = "aarch64-apple-darwin"
TARGETS = (WINDOWS, LINUX_X64, LINUX_ARM, MACOS_X64, MACOS_ARM)

CROSS_TOOLS = {"cargo-zigbuild": "0.25.0", "ziglang": "0.17.1"}
MACOS = (MACOS_X64, MACOS_ARM)
# The oldest macOS a macOS binary runs on, the first that runs on arm64.
MACOS_MINIMUM = "11.0"
STUBS = SERVICE / "macos-stubs"
SOURCES = ("src", "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo", STUBS.name)


def fail(reason):
    sys.exit(f"build.py: {reason}")


def find_host_target():
    """The target of the binary this system runs. Windows on Arm runs the x64
    build."""
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS_ARM if arm else MACOS_X64
    if sys.platform == "linux":
        return LINUX_ARM if arm else LINUX_X64
    fail(f"no build for {sys.platform}")


def find_build_home():
    """The folder for the build's tools and output on Windows, else None."""
    if sys.platform != "win32":
        return None
    if Path("D:/").is_dir():
        return Path(r"D:\compass\service-build")
    return SERVICE / "target" / "build-home"


def find_target_dir(home):
    if home is None:
        return SERVICE / "target"
    checkout = hashlib.sha256(os.path.normcase(str(REPO)).encode("utf-8")).hexdigest()[:12]
    return home / f"target-{checkout}"


def run_git(*args):
    git = shutil.which("git")
    if git is None:
        fail("git is not on PATH, which the build needs for its code stamp")
    done = subprocess.run([git, "-C", str(SERVICE), *args], capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        fail(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def read_code_stamp():
    """The environment values that stamp the binary."""
    commit, time = run_git("log", "-1", "--format=%H %ct").split()
    edited = ""
    if run_git("status", "--porcelain", "--untracked-files=all", "--", *SOURCES):
        files = [path for name in SOURCES for path in [SERVICE / name, *(SERVICE / name).rglob("*")]]
        edited = str(int(max(path.stat().st_mtime for path in files if path.exists())))
    return {"COMPASS_STAMP_COMMIT": commit, "COMPASS_STAMP_TIME": time, "COMPASS_STAMP_EDITED": edited}


def parse_stamp(text):
    """The environment values of the `--stamp` value `text`."""
    found = re.fullmatch(r"([0-9a-f]{40}):([0-9]+)(?::([0-9]+))?", text)
    if not found:
        raise argparse.ArgumentTypeError("a stamp is COMMIT:TIME[:EDITED], COMMIT in 40 hex digits")
    commit, time, edited = found.groups()
    return {"COMPASS_STAMP_COMMIT": commit, "COMPASS_STAMP_TIME": time, "COMPASS_STAMP_EDITED": edited or ""}


def make_env(home, stamp=None):
    """The environment of a build stamped with `stamp`, the values of the
    checkout's code stamp when None."""
    env = dict(os.environ)
    # Either variable would replace the flags of `.cargo/config.toml`.
    env.pop("RUSTFLAGS", None)
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    env.update(stamp or read_code_stamp())
    # The linker reads it for the macOS targets alone.
    env["MACOSX_DEPLOYMENT_TARGET"] = MACOS_MINIMUM
    if home is not None:
        env["CARGO_HOME"] = str(home / "cargo")
    return env


def find_toolchain(env):
    """The folder of the toolchain that `rust-toolchain.toml` pins."""
    rustc = shutil.which("rustc")
    if rustc is None:
        fail("rustc is not on PATH (install the toolchain that rust-toolchain.toml names)")
    done = subprocess.run([rustc, "--print", "sysroot"], cwd=str(SERVICE), env=env, capture_output=True, text=True,
                          encoding="utf-8")
    if done.returncode:
        fail(f"rustc --print sysroot failed: {done.stderr.strip()}")
    return Path(done.stdout.strip())


def make_flag_args(target, renames):
    """Cargo arguments that give the compiler the flags of `target`, which join
    those of `.cargo/config.toml`. The compiler writes each folder of `renames`
    as its short name; of two that hold one file, the later wins. A macOS target
    built away from a Mac finds its frameworks in `STUBS`."""
    flags = [f"--remap-path-prefix={folder}={name}" for folder, name in renames]
    if target in MACOS and sys.platform != "darwin":
        flags += [f"-Lframework={STUBS}", f"-Clink-arg=-F{STUBS}"]
    return ["--config", f"target.{target}.rustflags={json.dumps(flags, ensure_ascii=False)}"]


def list_private_strings(folders):
    """What no binary may hold: each of `folders` and the home folder, with
    either separator, the user's name, and the start of a path under `Users`."""
    user = Path.home()
    found = {"Users\\", "Users/"}
    for folder in [*folders, user]:
        found.update({str(folder), str(folder).replace("\\", "/")})
    # A shorter name is found by chance in any binary.
    if user.parent.name == "Users" and len(user.name) >= 4:
        found.add(user.name)
    return sorted(found)


def check_private(binary, private):
    """Fails the build when `binary` holds one of the strings `private`, in any
    letter case."""
    data = binary.read_bytes().lower()
    held = [text for text in private if text.encode("utf-8").lower() in data]
    if held:
        fail(f"{binary} holds paths or names of this machine: {', '.join(held)}")


def prepare_cross_env(home, env):
    """`(cargo-zigbuild command, environment)` for the targets zig links. On
    Windows the tools are a venv under the build home, made at the pinned
    versions when absent; elsewhere they are the ones on PATH."""
    if home is None:
        tool = shutil.which("cargo-zigbuild")
        if tool is None:
            fail("cargo-zigbuild is not on PATH (pip install "
                 + " ".join(f"{name}=={version}" for name, version in CROSS_TOOLS.items()) + " in a venv)")
        return tool, env
    venv = home / "venv"
    scripts = venv / "Scripts"
    packages = venv / "Lib" / "site-packages"
    wanted = [f"{name}=={version}" for name, version in CROSS_TOOLS.items()]
    installed = all((packages / f"{name.replace('-', '_')}-{version}.dist-info").is_dir()
                    for name, version in CROSS_TOOLS.items())
    if not installed:
        if not (scripts / "python.exe").is_file():
            run([sys.executable, "-m", "venv", str(venv)], env)
        run([str(scripts / "python.exe"), "-m", "pip", "install", "--quiet", *wanted], env)
    env = dict(env)
    env["PATH"] = str(scripts) + os.pathsep + env.get("PATH", "")
    env["CARGO_ZIGBUILD_ZIG_PATH"] = str(packages / "ziglang" / "zig.exe")
    env["CARGO_ZIGBUILD_CACHE_DIR"] = str(home / "zig-cache" / "zigbuild")
    env["ZIG_GLOBAL_CACHE_DIR"] = str(home / "zig-cache" / "global")
    env["ZIG_LOCAL_CACHE_DIR"] = str(home / "zig-cache" / "local")
    return str(scripts / "cargo-zigbuild.exe"), env


def run(command, env):
    """Runs `command` in the crate's folder, where cargo reads
    `rust-toolchain.toml` and `.cargo/config.toml`; its output goes to stderr."""
    done = subprocess.run(command, cwd=str(SERVICE), env=env, stdout=sys.stderr)
    if done.returncode:
        fail(f"{Path(command[0]).name} exited {done.returncode}")


def build(command, target, target_dir, env, renames):
    """Builds `target` with `command` and returns the binary's path."""
    run([*command, "--release", "--locked", "--target", target, "--target-dir", str(target_dir),
         *make_flag_args(target, renames)], env)
    binary = target_dir / target / "release" / (NAME + (".exe" if target == WINDOWS else ""))
    if not binary.is_file():
        fail(f"the build of {target} left no {binary}")
    return binary


def build_tests(command, target, target_dir, env, renames):
    """Builds `tests/watch.rs` for `target` with `command`, and the service
    binary with it, and returns the test binary's path."""
    command = [*command, "--bins", "--test", "watch", "--locked", "--target", target, "--target-dir", str(target_dir),
               "--message-format=json-render-diagnostics", *make_flag_args(target, renames)]
    done = subprocess.run(command, cwd=str(SERVICE), env=env, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    if done.returncode:
        fail(f"{Path(command[0]).name} exited {done.returncode}")
    messages = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    built = [message["executable"] for message in messages
             if message.get("executable") and message["target"]["kind"] == ["test"]]
    if len(built) != 1:
        fail(f"the build of {target} names {len(built)} test binaries")
    return Path(built[0])


def read_version(binary):
    """The protocol number and code stamp that `--version` of `binary` prints."""
    done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, encoding="utf-8",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        fail(f"{binary} --version exited {done.returncode}: {done.stderr.strip()}")
    fields = dict(line.split(" ", 1) for line in done.stdout.strip().split("\n")[1:])
    commit, time = fields["commit"].split()
    edited = fields.get("edited")
    return int(fields["protocol"]), {"commit": commit, "time": int(time), "edited": int(edited) if edited else ""}


def ship(built, host):
    """Writes each of the `(target, binary)` pairs `built` and `manifest.json`
    into `bin/`. A Linux or macOS binary whose entry in git's index lacks the
    executable mode is staged with it. The builds share their sources and stamp,
    so the `host` binary, which runs here, gives the protocol and stamp of all of
    them."""
    protocol, stamp = read_version(dict(built)[host])
    folder = SERVICE / SHIPPED
    manifest, executable = {}, []
    for target, binary in built:
        name = f"{target}/{binary.name}"
        data = binary.read_bytes()
        (folder / target).mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        manifest[target] = {"file": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                            "protocol": protocol, "stamp": stamp}
        if target != WINDOWS:
            executable.append(f"{SHIPPED}/{name}")
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    listing = run_git("ls-files", "-s", "--", SHIPPED).split("\n")
    held = {line.split("\t", 1)[1] for line in listing if line.startswith("100755 ")}
    unset = [name for name in executable if name not in held]
    if unset:
        run_git("update-index", "--add", "--chmod=+x", "--", *unset)


def main():
    parser = argparse.ArgumentParser(description="Build the review service binary.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--host", action="store_true", help="the binary for this system")
    which.add_argument("--all", action="store_true", help="the binaries for the five systems")
    which.add_argument("--tests", choices=["linux"], help="the test binary of the folder watch for Linux x64")
    parser.add_argument("--ship", action="store_true", help="with --all, write the binaries the plugin carries")
    parser.add_argument("--stamp", type=parse_stamp, metavar="COMMIT:TIME[:EDITED]",
                        help="compile in this code stamp in place of the checkout's")
    args = parser.parse_args()
    if args.stamp and args.ship:
        parser.error("--stamp does not work with --ship: the plugin carries builds stamped by their sources")
    if args.ship and not args.all:
        parser.error("--ship works only with --all: the plugin carries one build of the same sources per system")
    if args.all and sys.platform != "win32":
        fail(f"--all runs on Windows, where {WINDOWS} links")
    cargo = shutil.which("cargo")
    if cargo is None:
        fail("cargo is not on PATH (install the toolchain that rust-toolchain.toml names)")

    home = find_build_home()
    target_dir = find_target_dir(home)
    env = make_env(home, args.stamp)
    host = find_host_target()
    cargo_home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo")
    rustup_home = Path(env.get("RUSTUP_HOME") or Path.home() / ".rustup")
    toolchain = find_toolchain(env)
    renames = [(REPO, "compass"), (target_dir, "target"), (cargo_home, "cargo"), (toolchain, "rust")]
    private = list_private_strings([folder for folder, _ in renames] + [rustup_home] + ([home] if home else []))

    def prepare_build(target):
        """`(command, environment)` that builds `target`."""
        if target == host:
            return [cargo, "build"], env
        zigbuild, cross_env = prepare_cross_env(home, env)
        return [zigbuild, "zigbuild"], cross_env

    if args.tests:
        command, build_env = prepare_build(LINUX_X64)
        tests = build_tests(command, LINUX_X64, target_dir, build_env, renames)
        sys.stderr.flush()
        print(tests)
        return
    built = []
    for target in TARGETS if args.all else (host,):
        command, build_env = prepare_build(target)
        binary = build(command, target, target_dir, build_env, renames)
        check_private(binary, private)
        built.append((target, binary))
    if args.ship:
        ship(built, host)
    sys.stderr.flush()
    for target, binary in built:
        data = binary.read_bytes()
        print(f"{target}: {binary}  {len(data)} bytes  sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
