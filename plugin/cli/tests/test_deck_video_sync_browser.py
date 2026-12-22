"""Videos played in step, in a headless browser, on a page the review service
shows and in a sandboxed `srcdoc` frame.

The clips are two tiny WebM files of 2 and 4 seconds, carried in the card as
`data:` addresses. The browser's media elements do the playing and the presses
are real mouse input, so this covers what stand-in videos cannot: that the
browser lets the videos start, keeps them together and takes a seek.
"""
import base64
import html
import json
import time
from pathlib import Path

import pytest

from tests import review_browser as rb

CHROME = rb.find_chrome()

pytestmark = [
    pytest.mark.e2e_browser,
    pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed"),
]

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "deck"

STATE = ("(function(){var v=Array.from(D.querySelectorAll('.cw-synced video'));"
         "return {times:v.map(function(x){return x.currentTime;}),"
         "paused:v.map(function(x){return x.paused;}),"
         "button:D.querySelector('.cw-play').textContent};})()")


def encode_clip(name):
    return "data:video/webm;base64," + base64.b64encode((FIXTURES / name).read_bytes()).decode("ascii")


def make_synced_cards():
    cards = rb.garden_cards()
    question = next(c for c in cards["cards"] if c["part"] == "question")
    question.pop("choices", None)
    question.pop("recommended", None)
    question["options"] = [
        {"id": "short", "kind": "video", "src": encode_clip("clip-short.webm"), "label": "Short run"},
        {"id": "neither", "kind": "text", "text": "Neither of the two"},
        {"id": "long", "kind": "video", "src": encode_clip("clip-long.webm"), "label": "Long run"},
    ]
    question["sync"] = True
    return cards, question["id"]


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    started = rb.HeadlessBrowser(CHROME, tmp_path_factory.mktemp("video-browser"))
    yield started
    started.close()


def test_one_control_drives_both_videos_on_the_review_page(browser):
    """Adversarial where: the browser refuses to start the second video, the
    videos part while playing, a seek moves one alone, or saving a pick fails
    because it carries the video bytes."""
    project = rb.GardenProject()
    try:
        cards, question = make_synced_cards()
        project.build_page(cards)
        project.commit_all("page with two videos")
        project.serve()
        review_id = project.request_review()
        browser.open(project.bar_url(review_id))
        browser.wait("!!(D && D.querySelector('.cn-mode') && F.CompassNotes)", seconds=20, frame=True,
                     what="the note layer")
        browser.eval("F.deckGoTo('slide-%s')" % question, frame=True)

        def press(selector):
            rect = browser.eval(
                "(function(){var e=D.querySelector(%s);e.scrollIntoView({block:'center'});"
                "var r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2];})()"
                % json.dumps(selector), frame=True)
            x, y = browser.frame_offset()
            browser.click(rect[0] + x, rect[1] + y)

        browser.wait("Array.from(D.querySelectorAll('.cw-synced video')).every(function(v){"
                     "return v.readyState>=2;})", frame=True, what="both videos loaded")
        boxes = browser.eval("Array.from(D.querySelectorAll('.cw-synced video')).map(function(v){"
                             "var r=v.getBoundingClientRect();return [r.top,r.left,r.width];})", frame=True)
        assert boxes[0][0] == boxes[1][0] and boxes[0][1] + boxes[0][2] <= boxes[1][1]

        press(".cw-play")
        browser.wait("D.querySelectorAll('video')[0].currentTime>0.8", frame=True, what="playing")
        playing = browser.eval(STATE, frame=True)
        assert playing["paused"] == [False, False] and playing["button"] == "Pause"
        assert abs(playing["times"][0] - playing["times"][1]) < 0.25

        press(".cw-play")
        stopped = browser.eval(STATE, frame=True)
        assert stopped["paused"] == [True, True]
        time.sleep(0.5)
        assert browser.eval(STATE, frame=True) == stopped

        browser.eval("(function(){var s=D.querySelector('.cw-seek');s.value='1.5';"
                     "s.dispatchEvent(new F.Event('input'));return true;})()", frame=True)
        browser.wait("Array.from(D.querySelectorAll('.cw-synced video')).every(function(v){"
                     "return !v.seeking && Math.abs(v.currentTime-1.5)<0.05;})", frame=True, what="the seek")

        press(".cw-play")
        browser.wait("D.querySelector('.cw-play').textContent==='Play' && "
                     "D.querySelectorAll('video')[1].ended", seconds=20, frame=True, what="the longer video's end")
        assert browser.eval(STATE, frame=True)["paused"] == [True, True]

        press(".cw-option[data-option=long] .cw-label")
        browser.wait("(D.querySelector('.cw-synced .answer-state')||{}).textContent==='Saved'", frame=True,
                     what="the pick saved")
        notes = next((project.vault / "tmp" / "review").glob("%s.notes.*.json" % review_id))
        saved = json.loads(notes.read_text(encoding="utf-8"))
        assert saved["answers"][question]["choice"] == "long"
        assert len(notes.read_bytes()) < 8000
    finally:
        browser.open("about:blank")
        project.stop_service()
        project.remove()


def test_the_videos_play_together_in_a_sandboxed_srcdoc_frame(browser, tmp_path):
    """Adversarial where: the frame the Obsidian panel makes, with scripts and
    no same origin, cannot load a `data:` video or start two from one press."""
    widgets = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "widgets" / "index.js"
    options = make_synced_cards()[0]["cards"]
    options = next(c for c in options if c.get("sync"))["options"]
    inner = """<!doctype html><body style="margin:0">
<fieldset data-sync="yes"></fieldset>
<script>%s</script>
<script>
var set = document.querySelector("fieldset");
var choice = CompassWidgets.filter(function (e) { return e.type.name === "choice"; })[0];
var widget = choice.factory({ doc: document, element: set, save: function () {} });
widget.restore({ options: %s });
widget.draw(set);
setInterval(function () {
  var videos = Array.prototype.slice.call(document.querySelectorAll("video"));
  var box = document.querySelector(".cw-play").getBoundingClientRect();
  parent.postMessage({ ready: videos.every(function (v) { return v.readyState >= 2; }),
    times: videos.map(function (v) { return v.currentTime; }),
    paused: videos.map(function (v) { return v.paused; }),
    play: [box.left + box.width / 2, box.top + box.height / 2] }, "*");
}, 100);
</script></body>""" % (widgets.read_text(encoding="utf-8"), json.dumps(options))
    host = tmp_path / "host.html"
    host.write_text(
        '<!doctype html><body style="margin:0"><iframe sandbox="allow-scripts" '
        'style="border:0;width:900px;height:800px" srcdoc="%s"></iframe><script>'
        'addEventListener("message", function (e) { window.seen = e.data; });</script>'
        % html.escape(inner), encoding="utf-8")
    browser.open(host.as_uri())
    ready = browser.wait("window.seen && window.seen.ready && window.seen", what="the videos in the frame")
    browser.click(*ready["play"])
    playing = browser.wait("window.seen.times[0]>0.8 && window.seen", what="playing in the frame")
    assert playing["paused"] == [False, False]
    assert abs(playing["times"][0] - playing["times"][1]) < 0.25
