"""The files beside a review's page: which file an address names, the answer that
serves it, and the script that makes a served page's relative addresses name
the route `/r/<id>/<i>/<token>/files/`."""

import os
import re
from pathlib import Path
from urllib.parse import unquote

TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".svg": "image/svg+xml", ".mp4": "video/mp4", ".webm": "video/webm",
         ".json": "application/json; charset=utf-8", ".css": "text/css; charset=utf-8", ".woff2": "font/woff2"}
# The record in the folder of the review folder that names the Python service.
SECRET_NAME = "serve-python.json"
# The records that hold a service's secret, wherever they lie: a page reads none.
_SECRET_NAMES = {"serve.json", SECRET_NAME, "review-service.json"}
_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})")
# The rest of a start tag: a `>` inside a quoted attribute does not end it.
_TAG_REST = r"""(?=[\s/>])(?:[^>"']|"[^"]*"|'[^']*')*>"""
_OPENERS = [re.compile(start + _TAG_REST, re.IGNORECASE) for start in ("<head", "<html", "<!doctype")]

# Adds the `<base>` naming the page's files, built from the address the page was
# opened at so the page's text holds no token, and keeps an address that is only
# a fragment on the page itself: under that base a link, a script or a history
# change would take it to the files route.
BASE_SCRIPT = r"""
(function () {
  var base = document.createElement("base");
  base.href = location.pathname.replace(/\/+$/, "") + "/files/";
  document.currentScript.after(base);
  ["pushState", "replaceState"].forEach(function (name) {
    var made = history[name];
    history[name] = function (state, title, url) {
      if (typeof url === "string" && url.charAt(0) === "#") url = location.href.split("#")[0] + url;
      return made.call(history, state, title, url);
    };
  });
  window.addEventListener("click", function (event) {
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    var href = link && link.getAttribute("href");
    if (!href || href.charAt(0) !== "#" || (link.getAttribute("target") || "_self") !== "_self") return;
    event.preventDefault();
    location.hash = href;
  });
  // A script that sends the page to a fragment (`location.href = "#x"`).
  if (window.navigation) window.navigation.addEventListener("navigate", function (event) {
    var url = event.destination.url;
    if (!event.cancelable || url.indexOf(document.baseURI + "#") !== 0) return;
    event.preventDefault();
    location.hash = url.slice(url.indexOf("#"));
  });
})();
"""


def with_base(page_text, masked):
    """`page_text` with BASE_SCRIPT right after its head opener, else its html
    opener, else its doctype, else at the start.
    `masked` is the same text with comments and script and style bodies blanked.
    A page that sets a base address of its own is returned unchanged."""
    if re.search(r"<base\b[^>]*\shref\s*=", masked, re.IGNORECASE):
        return page_text
    opener = next(filter(None, (pattern.search(masked) for pattern in _OPENERS)), None)
    at = opener.end() if opener else 0
    return f"{page_text[:at]}<script>{BASE_SCRIPT}</script>{page_text[at:]}"


def _is_private(target, private):
    """Whether `target` is in the review folder `private` or has the name of a
    record that holds a secret. Letter case is ignored, as some disks do."""
    parts, hidden = ([part.casefold() for part in path.parts] for path in (target, private))
    return parts[:len(hidden)] == hidden or parts[-1] in _SECRET_NAMES


def find(folder, private, relative):
    """The file the percent-encoded path segments `relative` name inside
    `folder`, or None: a segment that is empty, `.`, `..` or holds a separator,
    a colon or a NUL; a file that resolves outside `folder`; one inside `private`
    or named as a record that holds a secret; and a type outside TYPES."""
    parts = [unquote(part) for part in relative]
    if any(part in ("", ".", "..") or set(part) & set("/\\:\0") for part in parts):
        return None
    try:
        root = Path(folder).resolve()
        target = root.joinpath(*parts).resolve()
        if root not in target.parents or _is_private(target, Path(private).resolve()) or not target.is_file():
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return target if target.suffix.lower() in TYPES else None


def read_range(header, size):
    """`(first, last)` of the one byte range `header` asks of `size` bytes; None
    to send them all, for no header and one this reads no single range from;
    False when the range holds no byte of them."""
    found = _RANGE.fullmatch((header or "").strip())
    if found is None or found.group(1) == found.group(2) == "":
        return None
    first, last = found.groups()
    if not first:
        count = int(last)
        return (max(0, size - count), size - 1) if count and size else False
    first = int(first)
    if last and int(last) < first:
        return None
    if first >= size:
        return False
    return first, min(int(last), size - 1) if last else size - 1


class Part:
    """The next `count` bytes of an open file, read as they are asked for."""

    def __init__(self, stream, count):
        self.stream = stream
        self.left = count

    def read(self, count):
        data = self.stream.read(min(count, self.left))
        self.left -= len(data)
        return data

    def close(self):
        self.stream.close()


def answer(target, asked):
    """`(status, header pairs, Part or None)` for the file `target` and the
    request headers `asked`; OSError when the file cannot be opened."""
    stream = open(target, "rb")
    held = os.fstat(stream.fileno())
    size = held.st_size
    etag = f'"{held.st_mtime_ns:x}-{size:x}"'
    headers = [("ETag", etag), ("X-Content-Type-Options", "nosniff")]
    if {etag, "*"} & {tag.strip() for tag in (asked.get("If-None-Match") or "").split(",")}:
        stream.close()
        return 304, headers, None
    span = read_range(asked.get("Range"), size) if asked.get("If-Range") in (None, etag) else None
    if span is False:
        stream.close()
        return 416, [*headers, ("Content-Range", f"bytes */{size}"), ("Content-Length", 0)], None
    kind = TYPES[target.suffix.lower()]
    headers += [("Content-Type", kind), ("Accept-Ranges", "bytes")]
    if kind == "image/svg+xml":
        headers.append(("Content-Security-Policy", "sandbox"))
    status, first, count = 200, 0, size
    if span is not None:
        status, first, count = 206, span[0], span[1] - span[0] + 1
        headers.append(("Content-Range", f"bytes {span[0]}-{span[1]}/{size}"))
    stream.seek(first)
    return status, [*headers, ("Content-Length", count)], Part(stream, count)
