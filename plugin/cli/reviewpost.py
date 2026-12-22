"""`compass review --reply` and `--progress`, handed to the project's running
review service, which holds the review library loaded, so the command costs an
interpreter and one round trip on the loopback. The module imports only what
the interpreter has built in.

`send(args)` returns the command's exit code, or None when no service of the
project proves it holds the secret: the command then does the work itself.

The request is `POST /command` with the body `{"args": [...]}` and the header
`X-Compass-Proof`, `prove(secret, "command", body)`; the secret itself is never
sent. The answer is `<exit code>\\n<line for stderr>` with the same header over
`"answer"`, the body asked and the answer's, so only a holder of the secret can
report a write.
"""

import os
import sys
from _json import encode_basestring_ascii
from _socket import AF_INET, SOCK_STREAM, socket

try:
    from _sha2 import sha256
except ImportError:
    from hashlib import sha256

PROOF_HEADER = "X-Compass-Proof"
ANSWER_SECONDS = 60
CONNECT_SECONDS = 1.0


def prove(secret, purpose, message):
    """The hex HMAC-SHA256 under `secret` of `purpose`, a NUL and `message`."""
    key = secret.encode("utf-8")
    if len(key) > 64:
        key = sha256(key).digest()
    key = key.ljust(64, b"\0")
    inner = sha256(bytes(byte ^ 0x36 for byte in key) + purpose.encode("ascii") + b"\0" + message).digest()
    return sha256(bytes(byte ^ 0x5C for byte in key) + inner).hexdigest()


def is_alive(pid):
    """Whether a process `pid` runs. A process this user may not ask about
    counts as running; so does every pid where the question cannot be asked
    without touching the process."""
    if sys.platform != "win32":
        if not os.path.isdir("/proc"):
            return True
        return os.path.exists(f"/proc/{pid}")
    import _winapi

    try:
        handle = _winapi.OpenProcess(0x1000, False, pid)
    except OSError as error:
        return error.winerror == 5
    except (OverflowError, ValueError):
        return False
    try:
        return _winapi.GetExitCodeProcess(handle) == _winapi.STILL_ACTIVE
    finally:
        _winapi.CloseHandle(handle)


def takes(args):
    """Whether `args`, the words after `compass review`, are a whole `--reply`
    or `--progress` command."""
    if "-h" in args or "--help" in args:
        return False
    if len(args) == 4 and args[0] == "--reply":
        return True
    if len(args) < 4 or args[0] != "--progress":
        return False
    rest = args[4:]
    return (len(rest) in (0, 4) and set(rest[::2]) in (set(), {"--step", "--of"})
            and all(value.isascii() and value.isdigit() for value in rest[1::2]))


def read_service():
    """`(port, secret)` of the running service of the project the command runs
    in (`CLAUDE_PROJECT_DIR`, else the nearest folder upward holding
    `.compass`), or None."""
    named = os.environ.get("CLAUDE_PROJECT_DIR")
    vault = os.path.join(named, ".compass") if named else ""
    if not os.path.isdir(vault):
        current = folder = os.path.realpath(os.getcwd())
        while True:
            parent = os.path.dirname(folder)
            if folder != current and parent == folder:
                return None
            vault = os.path.join(folder, ".compass")
            if os.path.isdir(vault):
                break
            if parent == folder:
                return None
            folder = parent
    try:
        with open(os.path.join(vault, "tmp", "review", "serve.json"), "rb") as handle:
            text = handle.read().decode("utf-8")
        fields = {}
        for part in text.strip().strip("{}").split(","):
            name, _, value = part.partition(":")
            fields[name.strip().strip('"')] = value.strip().strip('"')
        port, pid, secret = int(fields["port"]), int(fields["pid"]), fields["secret"]
    except (OSError, ValueError, KeyError, UnicodeDecodeError):
        return None
    return (port, secret) if 0 < port < 65536 and secret and is_alive(pid) else None


def exchange(connection, request):
    """The whole answer to `request`: everything read until the service closes."""
    connection.sendall(request)
    answer = bytearray()
    while True:
        data = connection.recv(65536)
        if not data:
            return bytes(answer)
        answer += data


def send(args):
    if not takes(args):
        return None
    service = read_service()
    if service is None:
        return None
    port, secret = service
    body = ('{"args": [' + ", ".join(encode_basestring_ascii(word) for word in args) + "]}").encode("ascii")
    head = (f"POST /command HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
            f"{PROOF_HEADER}: {prove(secret, 'command', body)}\r\n\r\n").encode("ascii")
    connection = socket(AF_INET, SOCK_STREAM)
    try:
        connection.settimeout(CONNECT_SECONDS)
        try:
            connection.connect(("127.0.0.1", port))
        except OSError:
            return None
        connection.settimeout(ANSWER_SECONDS)
        try:
            answer = exchange(connection, head + body)
        except OSError as error:
            sys.stderr.write(f"compass review: the review service did not answer ({error}); "
                             "read the review before running this again\n")
            return 1
    finally:
        connection.close()
    headers, _, said = answer.partition(b"\r\n\r\n")
    wanted = f"{PROOF_HEADER}: {prove(secret, 'answer', body + said)}".encode("ascii")
    if wanted not in headers.split(b"\r\n"):
        return None
    code, _, message = said.decode("utf-8", "replace").partition("\n")
    if message:
        try:
            sys.stderr.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
        sys.stderr.write(message)
    return int(code)
