"""Page screenshots from one shared headless browser.

`take` photographs a URL or a file into a PNG. The first call starts a
headless Chrome or Edge with no window; later calls reuse it and its one tab.
`stop` ends the browser.
"""

import re
from collections import namedtuple
from pathlib import Path
from typing import Optional, Union

import shotlib

URL_START = re.compile(r"^(https?|file|data|about):", re.IGNORECASE)

Shot = namedtuple("Shot", "path started")
Shot.__doc__ = ("A written screenshot: `path` is the PNG file and `started` "
                "is true when the call started the shared browser, false "
                "when it reused the running one.")


def _resolve_url(target: Union[str, Path]) -> str:
    """The URL for `target`: itself when it is a URL, else the file's
    `file://` address."""
    target = str(target)
    if URL_START.match(target):
        return target
    path = Path(target)
    if not path.is_file():
        raise FileNotFoundError(f"no such file: {target}")
    return path.resolve().as_uri()


def _whole_number(name: str, value: int, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) \
            or value < minimum:
        raise ValueError(f"{name} must be a whole number of at least "
                         f"{minimum}, not {value!r}")
    return value


def take(target: Union[str, Path], out: Union[str, Path],
         width: int = shotlib.DEFAULT_WIDTH,
         height: int = shotlib.DEFAULT_HEIGHT,
         wait_ms: int = shotlib.DEFAULT_WAIT_MS,
         full_page: bool = False) -> Shot:
    """Screenshot a URL or file to a PNG with the shared headless browser.

    `target` is a URL (http, https, file, data, about) or a path to a file on
    disk. `out` is the PNG to write; its folders are created. `width` and
    `height` set the viewport in pixels, `wait_ms` pauses after the page
    loads, and `full_page` captures the whole page height, up to 16384
    pixels. Returns Shot(path, started). Raises FileNotFoundError for a
    missing file, ValueError for a bad number, and shotlib.ShotError when no
    browser can be started or the page cannot be opened.
    """
    url = _resolve_url(target)
    taken = shotlib.take_shot(
        url, out, width=_whole_number("width", width, 1),
        height=_whole_number("height", height, 1),
        wait_ms=_whole_number("wait_ms", wait_ms, 0),
        full_page=bool(full_page))
    return Shot(Path(taken["out"]).resolve(), taken["started"])


def stop() -> Optional[int]:
    """End the shared screenshot browser; returns its pid or None.

    None means no browser was running.
    """
    return shotlib.stop()
