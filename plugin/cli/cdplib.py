"""A minimal Chrome DevTools Protocol client on the standard library.

`fetch_json` reads and writes the browser's HTTP endpoints (`/json/version`,
`/json/list`, `/json/new`). `Socket` is a WebSocket client for one DevTools
target: it sends masked text frames, reads text frames (continuations,
pings and close frames included) and answers each `call` with its result.
Events the browser sends between a call and its answer are skipped.
"""

import base64
import http.client
import json
import os
import socket
import struct
import urllib.parse

CALL_TIMEOUT = 60
HTTP_TIMEOUT = 5


class CdpError(RuntimeError):
    """A DevTools call failed."""


class CdpTransportError(CdpError):
    """The connection failed, closed, or carried an answer that is not
    DevTools protocol: the peer cannot be trusted to be the browser."""


class CdpCommandError(CdpError):
    """A live browser refused one call."""


def fetch_json(port, path, method="GET", host="127.0.0.1"):
    """The decoded JSON body of `method` on `http://host:port/path`."""
    connection = http.client.HTTPConnection(host, port, timeout=HTTP_TIMEOUT)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            raise CdpCommandError(
                f"{method} {path} answered {response.status}")
        return json.loads(body.decode("utf-8"))
    except (http.client.HTTPException, ValueError) as error:
        raise CdpTransportError(f"{method} {path} gave an unreadable "
                                f"answer: {error}") from error
    except OSError as error:
        raise CdpTransportError(f"{method} {path} failed: {error}") \
            from error
    finally:
        connection.close()


class Socket:
    """One WebSocket connection to a DevTools target."""

    def __init__(self, url):
        try:
            parts = urllib.parse.urlsplit(url)
            host, port = parts.hostname, parts.port
        except ValueError:
            host = port = None
        if not host or port is None:
            raise CdpTransportError(f"not a DevTools address: {url!r}")
        try:
            self.sock = socket.create_connection(
                (host, port), timeout=CALL_TIMEOUT)
        except OSError as error:
            raise CdpTransportError(
                f"cannot reach DevTools at {url}: {error}") from error
        try:
            self._handshake(parts)
        except BaseException:
            self.sock.close()
            raise
        self.next_id = 0

    def _handshake(self, parts):
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query
                                      else "")
        request = (f"GET {path} HTTP/1.1\r\nHost: {parts.hostname}:"
                   f"{parts.port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                   f"Sec-WebSocket-Version: 13\r\n\r\n")
        self._send_raw(request.encode("ascii"))
        reply = b""
        while b"\r\n\r\n" not in reply:
            reply += self._read(1)
        if b" 101 " not in reply.split(b"\r\n")[0]:
            raise CdpTransportError(
                "DevTools refused the WebSocket connection")

    def _send_raw(self, data):
        try:
            self.sock.sendall(data)
        except OSError as error:
            raise CdpTransportError(
                f"DevTools connection failed: {error}") from error

    def _read(self, count):
        data = b""
        while len(data) < count:
            try:
                chunk = self.sock.recv(count - len(data))
            except OSError as error:
                raise CdpTransportError(f"DevTools connection failed: "
                                        f"{error}") from error
            if not chunk:
                raise CdpTransportError("DevTools closed the connection")
            data += chunk
        return data

    def _send(self, opcode, body):
        header = bytearray([0x80 | opcode])
        if len(body) < 126:
            header.append(0x80 | len(body))
        elif len(body) < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", len(body))
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", len(body))
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        self._send_raw(bytes(header) + mask + masked)

    def _read_message(self):
        """The next complete text message; pings are answered, a close
        frame raises."""
        payload = b""
        while True:
            first, second = self._read(2)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            data = self._read(length)
            opcode = first & 0x0F
            if opcode == 0x8:
                raise CdpTransportError("DevTools closed the connection")
            if opcode == 0x9:
                self._send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            payload += data
            if first & 0x80:
                return payload

    def call(self, method, params=None):
        """Send one command and return its `result`. A browser that answers
        with an error raises `CdpCommandError`; a reply that is not a
        DevTools message raises `CdpTransportError`."""
        self.next_id += 1
        body = json.dumps({"id": self.next_id, "method": method,
                           "params": params or {}}).encode("utf-8")
        self._send(0x1, body)
        while True:
            try:
                message = json.loads(self._read_message().decode("utf-8"))
            except ValueError as error:
                raise CdpTransportError(
                    f"{method}: the reply is not JSON") from error
            if not isinstance(message, dict):
                raise CdpTransportError(
                    f"{method}: the reply is not a DevTools message")
            if message.get("id") == self.next_id:
                if "error" in message:
                    raise CdpCommandError(f"{method}: {message['error']}")
                result = message.get("result", {})
                if not isinstance(result, dict):
                    raise CdpTransportError(
                        f"{method}: the result is not an object")
                return result

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass
