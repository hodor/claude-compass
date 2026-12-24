"""Tests for the files the note service serves beside a review's page.

The interface these tests pin.

    GET /r/<id>/<i>/<token>/files/<relative path>
        The file `<relative path>` names inside the folder of the listed page at
        position `<i>`, after `..` and symlinks are resolved. Answered only for
        png, jpg, gif, webp, svg, mp4, webm, json, css and woff2, with the
        type's Content-Type, `X-Content-Type-Options: nosniff`, an ETag,
        `Cache-Control: no-cache` and `Accept-Ranges: bytes`; 206 for one byte
        range, 416 for a range past the end, 304 for a matching If-None-Match.
        404 for everything else, 403 for a wrong token.

A script in the served page adds a `<base href>` naming that route, so its
relative addresses reach it; a page that sets a `<base href>` of its own keeps
it. The script reads the route from the page's address, so the page's text
holds no token.
"""

import json
import os
import socket
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewfiles  # noqa: E402
import reviewlib  # noqa: E402
from tests.test_review_serve import ServeProject, http_request, token_for  # noqa: E402

PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp",
    "svg": "image/svg+xml", "mp4": "video/mp4", "webm": "video/webm",
    "json": "application/json; charset=utf-8", "css": "text/css; charset=utf-8", "woff2": "font/woff2",
}
BIG = 24 * 1024 * 1024


def link_folder(target, link):
    """A link to the folder `target`: a symlink, or a junction where Windows
    refuses one."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))


def unlink_folder(link):
    try:
        os.unlink(link)
    except OSError:
        os.rmdir(link)


class FileRoute(ServeProject):
    def setUp(self):
        super().setUp()
        self.folder = self.page.parent
        self.assets = self.folder / "SPEC-001-x"
        self.assets.mkdir()
        (self.assets / "size 10.png").write_bytes(PICTURE)
        (self.folder / "beside.png").write_bytes(PICTURE)

    def files(self, relative, **kw):
        return self.path(tail="/files/" + relative, **kw)

    def fetch(self, service, relative, headers=None, **kw):
        return http_request(service.port, "GET", self.files(relative, **kw), headers=headers)

    # -- what is served ---------------------------------------------------

    def test_a_picture_beside_the_page_is_served_with_its_type_and_cache_headers(self):
        """Adversarial where: the route is missing, a percent-encoded space is
        not decoded, a query is taken as part of the name, or the answer can be
        sniffed or is never revalidated."""
        service = self.serve()
        for relative in ("SPEC-001-x/size%2010.png", "beside.png", "beside.png?v=2"):
            with self.subTest(relative):
                status, headers, body = self.fetch(service, relative)
                self.assertEqual(status, 200)
                self.assertEqual(body, PICTURE)
                self.assertEqual(headers["content-type"], "image/png")
                self.assertEqual(headers["content-length"], str(len(PICTURE)))
                self.assertEqual(headers["x-content-type-options"], "nosniff")
                self.assertEqual(headers["cache-control"], "no-cache")
                self.assertEqual(headers["accept-ranges"], "bytes")
                self.assertTrue(headers["etag"].startswith('"'), headers["etag"])
                self.assertNotIn("access-control-allow-origin", headers)

    def test_every_listed_type_has_its_content_type_and_svg_cannot_run_script(self):
        """Adversarial where: a type is missing or mislabelled, the extension is
        matched by case, or an SVG opened on its own runs script as the
        service."""
        for extension in TYPES:
            (self.folder / f"one.{extension}").write_bytes(b"x")
        (self.folder / "UPPER.PNG").write_bytes(b"x")
        service = self.serve()
        for extension, kind in TYPES.items():
            with self.subTest(extension):
                status, headers, body = self.fetch(service, f"one.{extension}")
                self.assertEqual((status, headers["content-type"], body), (200, kind, b"x"))
        self.assertEqual(self.fetch(service, "UPPER.PNG")[1]["content-type"], "image/png")
        self.assertEqual(self.fetch(service, "one.svg")[1]["content-security-policy"], "sandbox")

    def test_a_matching_etag_is_answered_304_and_a_changed_file_is_sent_again(self):
        """Adversarial where: the ETag is constant, so a redrawn picture is never
        loaded, or If-None-Match is ignored."""
        service = self.serve()
        etag = self.fetch(service, "beside.png")[1]["etag"]
        status, headers, body = self.fetch(service, "beside.png", {"If-None-Match": etag})
        self.assertEqual((status, body, headers["etag"]), (304, b"", etag))
        self.assertEqual(self.fetch(service, "beside.png", {"If-None-Match": "*"})[0], 304)
        (self.folder / "beside.png").write_bytes(PICTURE + b"more")
        status, headers, body = self.fetch(service, "beside.png", {"If-None-Match": etag})
        self.assertEqual((status, body), (200, PICTURE + b"more"))
        self.assertNotEqual(headers["etag"], etag)

    def test_a_closed_review_still_serves_the_files_of_its_page(self):
        """Adversarial where: the read-only page of a finished review loses its
        pictures."""
        service = self.serve()
        reviewlib.closed_path(self.request_path(self.rid)).write_bytes(b"")
        self.assertEqual(self.fetch(service, "beside.png")[0], 200)

    # -- ranges -----------------------------------------------------------

    def test_a_byte_range_is_answered_206_with_its_part(self):
        """Adversarial where: the end is taken as exclusive, a suffix range is
        read as a start, or an end past the file is not clamped."""
        service = self.serve()
        size = len(PICTURE)
        cases = {
            "bytes=0-3": (0, 3), "bytes=4-": (4, size - 1), "bytes=-3": (size - 3, size - 1),
            "bytes=10-10": (10, 10), f"bytes=5-{size + 100}": (5, size - 1), f"bytes=-{size + 9}": (0, size - 1),
        }
        for asked, (first, last) in cases.items():
            with self.subTest(asked):
                status, headers, body = self.fetch(service, "beside.png", {"Range": asked})
                self.assertEqual(status, 206)
                self.assertEqual(body, PICTURE[first:last + 1])
                self.assertEqual(headers["content-range"], f"bytes {first}-{last}/{size}")
                self.assertEqual(headers["content-length"], str(last - first + 1))

    def test_a_range_outside_the_file_is_416_and_one_the_service_does_not_read_sends_it_whole(self):
        """Adversarial where: a start past the end sends an empty 206, or a
        malformed or multiple range is an error."""
        (self.folder / "empty.png").write_bytes(b"")
        service = self.serve()
        size = len(PICTURE)
        for name, asked, held in (("beside.png", f"bytes={size}-", size), ("beside.png", "bytes=-0", size),
                                  ("empty.png", "bytes=0-", 0)):
            with self.subTest(asked, name=name):
                status, headers, body = self.fetch(service, name, {"Range": asked})
                self.assertEqual((status, body, headers["content-range"]), (416, b"", f"bytes */{held}"))
        for asked in ("bytes=0-1,4-5", "bytes=9-2", "bytes=-", "items=0-1", "bytes=a-b", "bytes=" + "9" * 40 + "-"):
            with self.subTest(asked):
                status, _, body = self.fetch(service, "beside.png", {"Range": asked})
                self.assertEqual((status, body), (200, PICTURE))

    def test_an_if_range_of_another_copy_sends_the_whole_file(self):
        """Adversarial where: a seek after the video was rewritten splices bytes
        of the new file into the old one."""
        service = self.serve()
        etag = self.fetch(service, "beside.png")[1]["etag"]
        status = self.fetch(service, "beside.png", {"Range": "bytes=0-3", "If-Range": etag})[0]
        self.assertEqual(status, 206)
        status, _, body = self.fetch(service, "beside.png", {"Range": "bytes=0-3", "If-Range": '"other"'})
        self.assertEqual((status, body), (200, PICTURE))

    # -- what is refused --------------------------------------------------

    def test_no_address_reaches_outside_the_page_folder(self):
        """Adversarial where: `..` or its encodings walk out, an absolute path
        or a drive replaces the folder, or a NUL or stream name slips past the
        type check."""
        outside = self.vault / "outside.png"
        outside.write_bytes(PICTURE)
        service = self.serve()
        absolute = outside.resolve().as_posix()
        for relative in (
            "../outside.png", "%2e%2e/outside.png", "%2E%2E%2Foutside.png", "..%2foutside.png",
            "..%5coutside.png", "..\\outside.png", "SPEC-001-x/../../outside.png",
            "SPEC-001-x/%2e%2e/%2e%2e/outside.png", "%252e%252e/outside.png", "SPEC-001-x/../beside.png",
            "./beside.png", "SPEC-001-x//size%2010.png", absolute, "/" + absolute.lstrip("/"),
            absolute.replace("/", "%2F").replace(":", "%3A"), "%5C%5Cserver%5Cshare%5Ca.png",
            "beside.png%00.png", "beside.png::$DATA", "beside.png%3A%3A%24DATA", "beside.png/", "",
        ):
            with self.subTest(relative):
                status, _, body = self.fetch(service, relative)
                self.assertEqual(status, 404)
                self.assertNotIn(PICTURE, body)

    def test_a_link_that_leaves_the_page_folder_is_not_followed(self):
        """Adversarial where: containment is checked on the written path and not
        on the resolved one."""
        away = self.base / "away"
        away.mkdir()
        (away / "secret.png").write_bytes(PICTURE)
        link = self.folder / "linked"
        link_folder(away, link)
        self.addCleanup(unlink_folder, link)
        service = self.serve()
        self.assertEqual(self.fetch(service, "linked/secret.png")[0], 404)

    def test_a_file_link_is_judged_by_the_file_it_names(self):
        """Adversarial where: the type is read from the link's name, so a link
        named as a picture serves any file."""
        (self.folder / "note.txt").write_text("private", encoding="utf-8")
        try:
            os.symlink(self.folder / "note.txt", self.folder / "note.png")
        except OSError:
            pytest.skip("this account cannot make a file symlink")
        service = self.serve()
        self.assertEqual(self.fetch(service, "note.png")[0], 404)

    def test_other_types_folders_and_missing_files_are_404(self):
        """Adversarial where: the allow list is a deny list, so the record, the
        page's own source or a folder is served."""
        for name in ("a.txt", "a.html", "a.py", "a.jpeg", "plain", ".env", "a.png.bak"):
            (self.folder / name).write_bytes(b"x")
        (self.folder / "dir.png").mkdir()
        service = self.serve()
        for relative in ("a.txt", "a.html", "a.py", "a.jpeg", "plain", ".env", "a.png.bak", "dir.png",
                         "SPEC-001-x", "missing.png", self.doc.name, self.page.name, "x" * 300 + ".png"):
            with self.subTest(relative):
                self.assertEqual(self.fetch(service, relative)[0], 404)

    def test_the_service_files_are_never_served_to_a_page_above_them(self):
        """Adversarial where: a page at the vault root reaches `serve.json` and
        the secret in it through the folder rule."""
        root_page = self.vault / "root.html"
        root_page.write_text("<!doctype html><html><head><title>r</title></head><body></body></html>",
                             encoding="utf-8")
        (self.vault / "tmp").mkdir(exist_ok=True)
        (self.vault / "tmp" / "draft.json").write_text("{}", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "root page")
        rid = self.send(str(root_page))["id"]
        service = self.serve()
        for held in ("tmp/serve-python.json", "review-service.json", "tmp/serve.json"):
            (self.vault / held).write_text('{"secret": "x"}', encoding="utf-8")
        for relative in ("tmp/review/serve.json", f"tmp/review/{rid}.request.json", "tmp/Review/serve.json",
                         "tmp/serve-python.json", "tmp/Serve-Python.json", "review-service.json",
                         "tmp/serve.json"):
            with self.subTest(relative):
                status, _, body = http_request(service.port, "GET", self.path(0, rid=rid, tail="/files/" + relative))
                self.assertEqual(status, 404)
                self.assertNotIn(b"secret", body)
        status = http_request(service.port, "GET", self.path(0, rid=rid, tail="/files/tmp/draft.json"))[0]
        self.assertEqual(status, 200)

    def test_only_the_token_of_the_review_and_a_listed_page_open_a_file(self):
        """Adversarial where: the route skips the token, takes another review's,
        serves beside the record, or takes a POST."""
        service = self.serve()
        other = token_for(self.secret(), self.rid + "x")
        for wrong in ("0" * 64, other, "short"):
            with self.subTest(wrong):
                status, _, body = self.fetch(service, "beside.png", token=wrong)
                self.assertEqual(status, 403)
                self.assertNotIn(PICTURE, body)
        self.assertEqual(self.fetch(service, "beside.png", index=0)[0], 404)
        self.assertEqual(self.fetch(service, "beside.png", index=7)[0], 404)
        self.assertEqual(self.fetch(service, "beside.png", index="x")[0], 400)
        self.assertEqual(self.fetch(service, "beside.png", rid="nope")[0], 404)
        self.assertEqual(http_request(service.port, "GET", self.path(tail="/files"))[0], 404)
        self.assertEqual(http_request(service.port, "POST", self.files("beside.png"), body={})[0], 404)
        self.assertEqual(http_request(service.port, "GET", self.files("beside.png"), host="evil.example")[0], 403)
        self.assertTrue(reviewlib.cancel(self.vault, self.rid))
        self.assertEqual(self.fetch(service, "beside.png")[0], 404)

    # -- the page ---------------------------------------------------------

    def base_tag(self):
        return f"<script>{reviewfiles.BASE_SCRIPT}</script>"

    def test_the_served_page_names_the_route_as_its_base_before_any_address(self):
        """Adversarial where: the base follows an element that names a file, is
        written inside a comment, or replaces a base the page sets itself."""
        service = self.serve()
        pages = {
            "a head": '<!doctype html><html><head><link rel="stylesheet" href="a.css"></head><body></body></html>',
            "a head named in a comment": '<!doctype html><!-- <head> --><html><head></head><body><img src="a.png">',
            "no head": '<!doctype html><html lang="en"><body><img src="a.png"></body></html>',
            "no html": '<!doctype html><img src="a.png">',
            "a closing bracket in the head tag": '<!doctype html><html><head data-x="a>b"><img src="a.png">',
        }
        for name, text in pages.items():
            with self.subTest(name):
                self.page.write_text(text, encoding="utf-8")
                served = self.get_page(service)[2]
                self.assertEqual(served.count(self.base_tag()), 1)
                self.assertNotIn(self.token(), served[:served.index('id="compass-notes-state"')])
                self.assertTrue(served.startswith("<!doctype html>"), served[:40])
                if 'data-x="a>b"' in text:
                    self.assertIn('<head data-x="a>b"><script>', served)
                address = 'href="a.css"' if "a.css" in text else 'src="a.png"'
                self.assertLess(served.index(self.base_tag()), served.index(address))
        own = '<!doctype html><html><head><base href="https://example.invalid/"></head><body></body></html>'
        self.page.write_text(own, encoding="utf-8")
        served = self.get_page(service)[2]
        self.assertNotIn(self.base_tag(), served)

    def test_a_page_to_read_names_the_route_as_its_base_too(self):
        """Adversarial where: only the page with the note layer gets the base."""
        path = self.request_path(self.rid)
        path.write_text(json.dumps({**self.request(self.rid), "read_only": True}), encoding="utf-8")
        service = self.serve()
        served = self.get_page(service)[2]
        self.assertNotIn("compass-notes-state", served)
        self.assertIn(self.base_tag(), served)

    # -- streaming --------------------------------------------------------

    def big_file(self):
        block = bytes(range(256)) * 4096
        with open(self.folder / "big.mp4", "wb") as out:
            for _ in range(BIG // len(block)):
                out.write(block)
        return block * (BIG // len(block))

    def ask_slowly(self, service):
        """A request for the big file whose answer nothing reads yet."""
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
        sock.settimeout(20)
        sock.connect(("127.0.0.1", service.port))
        sock.sendall(f"GET {self.files('big.mp4')} HTTP/1.1\r\nHost: 127.0.0.1:{service.port}\r\n\r\n"
                     .encode("latin-1"))
        self.addCleanup(sock.close)
        return sock

    def read_all(self, sock):
        data = bytearray()
        while True:
            chunk = sock.recv(1 << 20)
            if not chunk:
                return bytes(data).split(b"\r\n\r\n", 1)[1]
            data += chunk

    def test_a_large_file_is_read_as_the_client_takes_it(self):
        """Adversarial where: the whole video is read into memory, or one slow
        client holds up every other request."""
        content = self.big_file()
        service = self.serve()
        sock = self.ask_slowly(service)
        time.sleep(0.5)
        self.assertEqual(http_request(service.port, "GET", "/ping")[0], 200)
        held = max(len(connection.outbox) for connection in list(service.httpd.connections.values()))
        self.assertLess(held, 1024 * 1024)
        self.assertEqual(self.read_all(sock), content)

    def test_a_download_outlasting_the_request_time_is_not_cut(self):
        """Adversarial where: the timer that ends an answered connection ends a
        video that is still being taken."""
        content = self.big_file()
        service = self.serve(own=True)
        service.httpd.request_seconds = 0.3
        sock = self.ask_slowly(service)
        time.sleep(1.0)
        self.assertEqual(self.read_all(sock), content)

    def test_a_client_that_leaves_early_frees_the_file(self):
        """Adversarial where: an abandoned video keeps its file open, so it
        cannot be replaced on Windows."""
        self.big_file()
        service = self.serve()
        sock = self.ask_slowly(service)
        sock.recv(1024)
        sock.close()
        deadline = time.monotonic() + 5
        while True:
            try:
                os.replace(self.folder / "beside.png", self.folder / "big.mp4")
                break
            except PermissionError:
                self.assertLess(time.monotonic(), deadline, "the file is still held")
                time.sleep(0.05)
        self.assertEqual(http_request(service.port, "GET", "/ping")[0], 200)
