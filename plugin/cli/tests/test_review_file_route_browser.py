"""A review page with relative pictures, styles and videos beside it, in a
headless browser on the review bar: the files load, and the page's own
fragment links and history changes stay on the page's address."""

import base64
import html
import json
import shutil
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests import review_browser as rb

CHROME = rb.find_chrome()
FFMPEG = shutil.which("ffmpeg")

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed (shotlib.find_executable "
                                              "found none; set COMPASS_SHOT_BROWSER to its executable)"),
]

DOT = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
ADDED = """<div id="probe">
<link rel="stylesheet" href="pics/probe.css">
<img id="probe-picture" src="pics/dot%20one.png" alt="">
<a id="probe-link" href="#slide-c-finding">to the finding</a>
<svg width="20" height="20"><defs><rect id="probe-shape" width="10" height="10"/></defs>
<use id="probe-use" href="#probe-shape"/></svg>
</div>
"""


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("file-route-browser"))
    yield started
    started.close()


@pytest.fixture
def session(browser):
    project = rb.GardenProject()
    try:
        browser.open("about:blank")
        yield rb.ReviewSession(project, browser)
        browser.open("about:blank")
        project.stop_service()
    finally:
        project.stop_service()
        project.remove()


def add_to_page(session, markup):
    page = session.project.root / rb.PAGE_REL
    pictures = page.parent / "pics"
    pictures.mkdir(exist_ok=True)
    (pictures / "dot one.png").write_bytes(DOT)
    (pictures / "probe.css").write_text("#probe { letter-spacing: 7px }", encoding="utf-8")
    text = page.read_text(encoding="utf-8")
    end = text.rindex("</body>")
    page.write_text(text[:end] + markup + text[end:], encoding="utf-8")
    return pictures


def test_relative_files_load_and_the_page_keeps_its_own_address(session):
    add_to_page(session, ADDED)
    session.open_bar()
    session.frame_wait("D.getElementById('probe-picture').naturalWidth === 1", what="the picture beside the page")
    session.frame_wait("F.getComputedStyle(D.getElementById('probe')).letterSpacing === '7px'",
                       what="the stylesheet beside the page")
    address = session.frame_eval("F.location.pathname")
    assert "/files" not in address
    assert session.frame_eval("D.getElementById('probe-use').getBBox().width") == 10
    session.frame_eval("(F.probeMark = 1, F.deckGoTo('slide-c-question'), 1)")
    session.frame_wait("F.location.hash === '#slide-c-question'", what="the card's name in the address")
    assert session.frame_eval("F.location.pathname") == address
    session.frame_eval("(D.getElementById('probe-link').click(), 1)")
    session.frame_wait("F.location.hash === '#slide-c-finding' && F.deckCurrent() === 'slide-c-finding'",
                       what="the linked card")
    assert session.frame_eval("[F.location.pathname, F.probeMark]") == [address, 1]
    # A string timer runs as the frame's own script, so the address resolves as the page resolves it.
    # A sandboxed page gets no navigation events, so this jump reloads the page: it reaches its card
    # at the page's own address, and the page's script state starts again.
    session.frame_eval('(F.setTimeout("location.href = \'#slide-c-idea\'"), 1)')
    session.frame_wait("F.deckCurrent() === 'slide-c-idea'", what="the card the page sent itself to")
    assert session.frame_eval("F.location.pathname") == address


@pytest.mark.skipif(FFMPEG is None, reason="no ffmpeg to make a video")
def test_a_video_beside_the_page_plays_and_seeks(session):
    pictures = add_to_page(session, '<video id="probe-video" src="pics/clip.mp4" muted preload="auto"></video>\n')
    subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=20",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                    str(pictures / "clip.mp4")], check=True, timeout=120)
    session.open_bar()
    session.frame_wait("D.getElementById('probe-video').readyState >= 1", what="the video's length")
    session.frame_eval("(D.getElementById('probe-video').currentTime = 17, 1)")
    seen = session.frame_wait(
        "(function(v){return !v.seeking && v.readyState >= 2 && v.currentTime >= 17 && "
        "JSON.stringify([v.videoWidth, v.seekable.end(0)])})(D.getElementById('probe-video'))",
        what="the frame at 17 seconds")
    width, seekable = json.loads(seen)
    assert width == 640 and seekable >= 19


# The Obsidian panel draws a page in an opaque-origin `srcdoc` frame whose base
# is the page file's address; this host stands for the panel.
FRAME = """<!doctype html><head><base href="{origin}/specs/page.html?17"><script>({script})();</script></head>
<body><img id="picture" src="pics/dot.png"><a id="link" href="#one">one</a><script>
var seen = [];
function tell(name, value) {{ parent.postMessage([name, value], "*"); }}
window.onload = function () {{
  tell("picture", document.getElementById("picture").naturalWidth);
  window.onhashchange = function () {{ tell("hash", location.hash); }};
  try {{ history.replaceState(null, "", "#zero"); tell("replaced", location.hash); }}
  catch (error) {{ tell("replaced", String(error)); }}
  document.getElementById("link").click();
  setTimeout(function () {{ tell("alive", location.hash); }}, 500);
}};
</script></body>"""


def test_the_obsidian_frame_loads_relative_files_and_keeps_its_document(browser, tmp_path):
    main = (rb.CLI.parent / "obsidian" / "compass-review" / "main.js").read_text(encoding="utf-8")
    start = main.index("function keepFragmentsInPage()")
    script = main[start:main.index("\n}", start) + 2]
    (tmp_path / "specs" / "pics").mkdir(parents=True)
    (tmp_path / "specs" / "pics" / "dot.png").write_bytes(DOT)
    served = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path)))
    threading.Thread(target=served.serve_forever, daemon=True).start()
    try:
        origin = f"http://127.0.0.1:{served.server_port}"
        frame = html.escape(FRAME.format(origin=origin, script=script), quote=True)
        (tmp_path / "host.html").write_text(
            "<!doctype html><script>window.told = []; onmessage = function (e) { told.push(e.data); };</script>"
            f'<iframe sandbox="allow-scripts" srcdoc="{frame}"></iframe>', encoding="utf-8")
        browser.open(origin + "/host.html")
        browser.wait("told.some(function (t) { return t[0] === 'alive'; })", what="the frame still running")
        told = browser.eval("told")
    finally:
        served.shutdown()
        served.server_close()
    assert ["picture", 1] in told and ["replaced", "#zero"] in told, told
    assert [value for name, value in told if name in ("hash", "alive")][-2:] == ["#one", "#one"], told
