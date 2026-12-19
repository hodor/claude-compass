"""SVG animation probe: which library, if any, plays Compass's small interface
animations.

Three animations run in every candidate: a band that sweeps along the top
edge while work runs, a 16x16 pixel-art character with three looks (working,
done, waiting on you), and a card that slides in. The candidates are three
open source libraries (anime.js, Motion, SVG.js), plain CSS and plain SMIL.
Motion runs twice: its JavaScript `animate` and its Web Animations based
`animate` from `motion/mini`.

    python probe.py vendor              download each library's published
                                        minified file and build the slim
                                        variants the page inlines
    python probe.py record              write the page's Markdown record
    python probe.py page                build the review page, inline the
                                        libraries and check it
    python probe.py measure             open the page from disk in headless
                                        Chrome and write measure.json
    python probe.py choose --marks F    apply the pass rule to the marks

The pass rule is `passes` and `choose`: a candidate passes when it runs from a
page opened from disk in the browser, the Obsidian webview and the Visual Studio Code
webview, carries a licence that allows shipping, and adds at most 60 KB. Among
the passing candidates marked Good the smallest wins, and a tie goes to no
library, which means plain CSS and SMIL.

Scratch files (tarballs, built files, screenshots, measurements) live in
`.compass/tmp/svg-animation/`; the page and its record live in
`.compass/research/svg-animation-probe/`, or the folder COMPASS_SVG_PROBE_DIR names.
"""

import argparse
import base64
import hashlib
import html
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

SIZE_LIMIT_BYTES = 60 * 1024
PLACES = ("browser", "obsidian", "vscode")
SHIPPABLE_LICENCES = frozenset({"MIT", "Apache-2.0", "BSD-3-Clause"})


def passes(candidate):
    """True when the candidate runs from disk in every place, carries a
    licence that allows shipping and adds at most SIZE_LIMIT_BYTES. A place,
    licence or size that is missing counts as a failure."""
    places = candidate.get("runs_from_disk")
    if not isinstance(places, dict):
        return False
    if any(places.get(place) is not True for place in PLACES):
        return False
    licence = candidate.get("licence")
    if not isinstance(licence, str) or licence not in SHIPPABLE_LICENCES:
        return False
    size = candidate.get("added_bytes")
    if isinstance(size, bool) or not isinstance(size, int):
        return False
    return 0 <= size <= SIZE_LIMIT_BYTES


def choose(candidates, marks):
    """The name of the smallest candidate that passes and is marked Good, or
    None when none qualifies or two or more share the smallest size."""
    qualifying = [c for c in candidates
                  if marks.get(c.get("name")) == "Good" and passes(c)]
    if not qualifying:
        return None
    smallest = min(c["added_bytes"] for c in qualifying)
    winners = [c["name"] for c in qualifying if c["added_bytes"] == smallest]
    return winners[0] if len(winners) == 1 else None


# ----- paths

REPO = Path(__file__).resolve().parents[2]
COMPASS = REPO / "plugin" / "cli" / "compass"
SCRATCH = REPO / ".compass" / "tmp" / "svg-animation"
VENDOR = SCRATCH / "vendor"
SHOTS = SCRATCH / "shots"
VAULT_DIR = Path(os.environ.get("COMPASS_SVG_PROBE_DIR") or REPO / ".compass" / "research" / "svg-animation-probe")
RECORD = VAULT_DIR / "svg-animation-probe.md"
PAGE = VAULT_DIR / "svg-animation-probe.html"
CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
MEASURE_FILE = SCRATCH / "measure.json"
VENDOR_FILE = VENDOR / "vendor.json"
TODAY = "2026-12-19"

# ----- candidates

LIBRARIES = (
    {"key": "anime", "name": "anime.js", "package": "animejs",
     "version": "5.1.0", "file": "dist/bundles/anime.umd.min.js",
     "global": "AnimeProbe", "entry": 'export { animate } from "animejs";'},
    {"key": "motion", "name": "Motion", "package": "motion",
     "version": "15.0.3", "file": "dist/motion.js",
     "global": "MotionProbe", "entry": 'export { animate } from "motion";'},
    {"key": "motionmini", "name": "Motion-mini", "package": "motion",
     "version": "15.0.3", "file": "dist/motion.js",
     "global": "MotionMiniProbe",
     "entry": 'export { animate } from "motion/mini";'},
    {"key": "svgjs", "name": "SVG.js", "package": "@svgdotjs/svg.js",
     "version": "3.2.11", "file": "dist/svg.min.js",
     "global": "SVG", "entry": None},
)
# Looked at for size and licence only; no animation is written for them.
LISTED_ONLY = (
    {"key": "gsap", "name": "GSAP", "package": "gsap", "version": "3.15.1",
     "file": "dist/gsap.min.js"},
    {"key": "lottie", "name": "Lottie light", "package": "lottie-web",
     "version": "5.13.0", "file": "build/player/lottie_light.min.js"},
)
DECLARATIVE = (
    {"key": "css", "name": "CSS"},
    {"key": "smil", "name": "SMIL"},
)
COLUMN_ORDER = ("anime", "motion", "motionmini", "svgjs", "css", "smil")
MAX_MEMBER_BYTES = 8 * 1024 * 1024


def kb(size):
    return "%.1f KB" % (size / 1024.0)


# ----- vendor files

def _get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "svg-probe"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def _registry_entry(package, version):
    url = "https://registry.npmjs.org/%s/%s" % (
        urllib.parse.quote(package, safe="@"), version)
    return json.loads(_get(url).decode("utf-8"))


def _check_integrity(data, integrity):
    """Compare the tarball with the registry's sha512 digest."""
    if not integrity or not integrity.startswith("sha512-"):
        return False
    digest = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    if digest != integrity[len("sha512-"):]:
        raise RuntimeError("tarball digest differs from the registry's")
    return True


def _member_bytes(tarball, member):
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        handle = archive.extractfile("package/" + member)
        if handle is None:
            raise RuntimeError("%s is not a file in the package" % member)
        data = handle.read(MAX_MEMBER_BYTES + 1)
    if len(data) > MAX_MEMBER_BYTES:
        raise RuntimeError("%s is larger than %d bytes" % (
            member, MAX_MEMBER_BYTES))
    return data


def fetch_published(spec, vendor_dir):
    """Download one package once and keep its published minified file.
    Returns the vendor record for the library."""
    target = vendor_dir / spec["key"]
    target.mkdir(parents=True, exist_ok=True)
    entry = _registry_entry(spec["package"], spec["version"])
    tarball = _get(entry["dist"]["tarball"])
    verified = _check_integrity(tarball, entry["dist"].get("integrity"))
    data = _member_bytes(tarball, spec["file"])
    published = target / Path(spec["file"]).name
    published.write_bytes(data)
    return {
        "key": spec["key"], "name": spec["name"], "package": spec["package"],
        "version": entry["version"], "licence": entry.get("license"),
        "published_file": published.name, "published_bytes": len(data),
        "integrity_verified": verified,
    }


def build_slim(spec, record, vendor_dir):
    """Bundle only `animate` from the package with esbuild, as one minified
    script that sets a global. Returns the slim file's name and size."""
    work = vendor_dir / "_build"
    work.mkdir(parents=True, exist_ok=True)
    npm = shutil.which("npm")
    npx = shutil.which("npx")
    if not npm or not npx:
        raise RuntimeError("npm and npx are needed to build the slim files")
    if not (work / "package.json").exists():
        (work / "package.json").write_text("{\"private\": true}\n")
    subprocess.run([npm, "install", "--ignore-scripts", "--no-audit",
                    "--no-fund", "%s@%s" % (spec["package"], spec["version"]),
                    "esbuild"], cwd=str(work), check=True,
                   capture_output=True, timeout=600)
    entry = work / ("entry-%s.js" % spec["key"])
    entry.write_text(spec["entry"] + "\n", encoding="utf-8")
    out = vendor_dir / spec["key"] / ("%s-animate.min.js" % spec["key"])
    subprocess.run([npx, "--no-install", "esbuild", entry.name, "--bundle",
                    "--minify", "--format=iife",
                    "--global-name=%s" % spec["global"],
                    "--outfile=%s" % out], cwd=str(work), check=True,
                   capture_output=True, timeout=300)
    return out.name, out.stat().st_size


def vendor(vendor_dir=VENDOR):
    vendor_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for spec in LIBRARIES:
        record = fetch_published(spec, vendor_dir)
        if spec["entry"]:
            name, size = build_slim(spec, record, vendor_dir)
            record["shipped_file"], record["shipped_bytes"] = name, size
            record["shipped_note"] = "animate only, bundled with esbuild"
        else:
            record["shipped_file"] = record["published_file"]
            record["shipped_bytes"] = record["published_bytes"]
            record["shipped_note"] = "published file as is"
        records.append(record)
    for spec in LISTED_ONLY:
        record = fetch_published(spec, vendor_dir)
        record["listed_only"] = True
        records.append(record)
    VENDOR_FILE.write_text(json.dumps(records, indent=2) + "\n",
                           encoding="utf-8")
    return records


def read_vendor():
    return json.loads(VENDOR_FILE.read_text(encoding="utf-8"))


def read_measure():
    if MEASURE_FILE.is_file():
        return json.loads(MEASURE_FILE.read_text(encoding="utf-8"))
    return None


# ----- the candidate table the pass rule reads

def candidate_rows(records, measure=None):
    """One dict for each candidate in column order, in the shape `passes`
    reads. Only the browser place is ever measured; the other two stay out of
    `runs_from_disk` until they are measured."""
    by_key = {r["key"]: r for r in records if not r.get("listed_only")}
    results = (measure or {}).get("browser", {})
    rows = []
    for key in COLUMN_ORDER:
        if key in by_key:
            record = by_key[key]
            name, licence = record["name"], record["licence"]
            added = record["shipped_bytes"]
        else:
            name = next(d["name"] for d in DECLARATIVE if d["key"] == key)
            licence, added = "MIT", 0
        places = {}
        if key in results:
            places["browser"] = results[key] == "ok"
        rows.append({"key": key, "name": name, "runs_from_disk": places,
                     "licence": licence, "added_bytes": added})
    return rows


# ----- the animations

OVERVIEW_LINE = ("You decide which animations the review pages ship with, "
                 "by marking each candidate Good or Bad.")
PERIOD_MS = 3600
BAND = {"travel": 160, "ms": 1400}
BOB = {"rise": 3, "ms": 600}
CARD = {"from": -240, "ms": 800}
LOOK_NAMES = ("working", "done", "waiting on you")
LOOK_JUMP = 0.002


def look_points(index):
    """Opacity keyframes of one look over a period: on for its third of the
    period, with a short ramp at each edge."""
    start, end = index / 3.0, (index + 1) / 3.0
    points = []
    if index > 0:
        points += [[0, 0], [round(start, 4), 0],
                   [round(start + LOOK_JUMP, 4), 1]]
    else:
        points += [[0, 1]]
    if index < 2:
        points += [[round(end, 4), 1], [round(end + LOOK_JUMP, 4), 0],
                   [1, 0]]
    else:
        points += [[1, 1]]
    return points


CONFIG = {
    "period": PERIOD_MS, "band": BAND, "bob": BOB, "card": CARD,
    "looks": [look_points(i) for i in range(3)],
}

PALETTE = {"o": "#0b1118", "b": "#82c4ff", "l": "#c9e6ff", "w": "#f1f4f8",
           "k": "#0b1118", "y": "#ffd166", "g": "#62d68f", "r": "#ff8078"}
SPRITE_SIZE = 16


def _fill(canvas, x0, y0, x1, y1, char):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            canvas[y][x] = char


def _put(canvas, points, char):
    for x, y in points:
        canvas[y][x] = char


def sprite(look):
    """The 16x16 character as 16 strings of palette letters ('.' is clear)."""
    c = [["."] * SPRITE_SIZE for _ in range(SPRITE_SIZE)]
    _put(c, [(7, 0), (8, 0)], "y")
    _put(c, [(7, 1), (8, 1)], "o")
    _fill(c, 2, 2, 13, 9, "o")
    _fill(c, 3, 3, 12, 8, "b")
    _fill(c, 4, 4, 11, 7, "w")
    _fill(c, 4, 10, 11, 14, "o")
    _fill(c, 5, 11, 10, 13, "b")
    _put(c, [(7, 12), (8, 12)], "l")
    _put(c, [(4, 15), (5, 15), (10, 15), (11, 15), (3, 11), (12, 11)], "o")
    if look == 0:
        _put(c, [(5, 5), (6, 5), (9, 5), (10, 5), (7, 7), (8, 7)], "k")
        _put(c, [(14, 5), (15, 4), (15, 6), (1, 5), (0, 4), (0, 6)], "y")
    elif look == 1:
        _put(c, [(4, 5), (5, 4), (6, 5), (9, 5), (10, 4), (11, 5),
                 (6, 6), (9, 6), (7, 7), (8, 7)], "k")
        _put(c, [(12, 12), (13, 13), (14, 12), (15, 11)], "g")
    else:
        _put(c, [(5, 4), (5, 5), (10, 4), (10, 5), (7, 6), (8, 6), (7, 7),
                 (8, 7)], "k")
        _put(c, [(13, 0), (14, 0), (15, 0), (15, 1), (14, 2), (15, 2),
                 (14, 3), (14, 5)], "r")
    return ["".join(row) for row in c]


def sprite_rects(look):
    """The character's pixels as one rect for each horizontal run."""
    out = []
    for y, row in enumerate(sprite(look)):
        x = 0
        while x < len(row):
            char = row[x]
            if char == ".":
                x += 1
                continue
            end = x
            while end + 1 < len(row) and row[end + 1] == char:
                end += 1
            out.append('<rect x="%d" y="%d" width="%d" height="1" fill="%s" '
                       'stroke="none"/>' % (x, y, end - x + 1, PALETTE[char]))
            x = end + 1
    return "".join(out)


COLUMN_W, COLUMN_H, COLUMN_GAP = 240, 310, 10
SURFACE, SURFACE_2, BORDER = "#1b212a", "#2d394a", "#46546a"
ACCENT, MUTED = "#82c4ff", "#b9c3d0"


def _spline(values, key_times, splines, attr="transform", kind="translate",
            dur="2.8s", extra=""):
    return ('<animateTransform attributeName="%s" type="%s" values="%s" '
            'keyTimes="%s" calcMode="spline" keySplines="%s" dur="%s" '
            'repeatCount="indefinite"%s/>' % (
                attr, kind, values, key_times, splines, dur, extra))


def _smil(role, index=None):
    ease = ".42 0 .58 1"
    if role == "band":
        travel = BAND["travel"]
        return _spline("0 0;%d 0;0 0" % travel, "0;0.5;1",
                       "%s;%s" % (ease, ease), dur="%.1fs" % (BAND["ms"] * 2 / 1000))
    if role == "bob":
        return _spline("0 0;0 -%d;0 0" % BOB["rise"], "0;0.5;1",
                       "%s;%s" % (ease, ease), dur="%.1fs" % (BOB["ms"] * 2 / 1000))
    if role == "card":
        slide = CARD["ms"] / float(PERIOD_MS)
        return _spline("%d 0;0 0;0 0" % CARD["from"],
                       "0;%.4f;1" % slide, ".2 .8 .2 1;0 0 1 1",
                       dur="%.1fs" % (PERIOD_MS / 1000.0))
    points = CONFIG["looks"][index]
    times = ";".join("%s" % p[0] for p in points)
    values = ";".join("%s" % p[1] for p in points)
    return ('<animate attributeName="opacity" values="%s" keyTimes="%s" '
            'calcMode="linear" dur="%.1fs" repeatCount="indefinite"/>' % (
                values, times, PERIOD_MS / 1000.0))


def _wrap(tag, attrs, inner):
    return "<%s %s>%s</%s>" % (tag, attrs, inner, tag)


def column(key, label, instance, x=0, smil=False):
    """One candidate's column: the same drawing in every candidate; only the
    animation that moves it differs. A nested svg clips what slides out."""
    def moving(role, attrs, inner="", index=None):
        animation = _smil(role, index) if smil else ""
        if role == "band":
            return "<rect %s>%s</rect>" % (attrs, animation)
        return "<g %s>%s%s</g>" % (attrs, inner, animation)

    looks = []
    for i, name in enumerate(LOOK_NAMES):
        inner = ('<g transform="translate(72 50) scale(6)" '
                 'shape-rendering="crispEdges">%s</g>'
                 '<text x="120" y="168" text-anchor="middle" font-size="14">'
                 '%s</text>' % (sprite_rects(i), html.escape(name)))
        looks.append(moving(
            "look", 'data-role="look" data-look="%d" opacity="%d"' % (
                i, 1 if i == 0 else 0), inner, i))
    card_inner = (
        '<rect x="20" y="190" width="200" height="100" rx="8" fill="%s" '
        'stroke="%s" stroke-width="2"/>'
        '<rect x="34" y="204" width="90" height="10" rx="3" fill="%s" '
        'stroke="none"/>'
        '<rect x="34" y="226" width="170" height="7" rx="3" fill="%s" '
        'stroke="none"/>'
        '<rect x="34" y="242" width="150" height="7" rx="3" fill="%s" '
        'stroke="none"/>'
        '<rect x="34" y="258" width="120" height="7" rx="3" fill="%s" '
        'stroke="none"/>' % (SURFACE_2, ACCENT, ACCENT, MUTED, MUTED, MUTED))
    parts = [
        '<rect width="%d" height="%d" rx="8" fill="%s" stroke="%s"/>' % (
            COLUMN_W, COLUMN_H, SURFACE, BORDER),
        '<rect x="10" y="4" width="220" height="6" rx="3" fill="%s" '
        'stroke="none"/>' % SURFACE_2,
        moving("band", 'data-role="band" x="10" y="4" width="60" height="6" '
               'rx="3" fill="%s" stroke="none"' % ACCENT),
        '<text x="120" y="34" text-anchor="middle" font-size="16" '
        'font-weight="700">%s</text>' % html.escape(label),
        moving("bob", 'data-role="bob"', "".join(looks)),
        '<rect x="20" y="190" width="200" height="100" rx="8" fill="none" '
        'stroke="%s" stroke-dasharray="6 5"/>' % BORDER,
        moving("card", 'data-role="card"', card_inner),
    ]
    clip = "clip-%s-%s" % (key, instance)
    return ('<svg x="%d" y="0" width="%d" height="%d" viewBox="0 0 %d %d" '
            'data-cand="%s" data-inst="%s"><clipPath id="%s"><rect width="%d" '
            'height="%d"/></clipPath><g clip-path="url(#%s)">%s</g></svg>' % (
                x, COLUMN_W, COLUMN_H, COLUMN_W, COLUMN_H, key, instance,
                clip, COLUMN_W, COLUMN_H, clip, "".join(parts)))


def labels_for(records):
    """Column labels: the name and the size the page inlines."""
    sizes = {r["key"]: r["shipped_bytes"] for r in records
             if not r.get("listed_only")}
    names = {r["key"]: r["name"] for r in records}
    names.update({d["key"]: d["name"] for d in DECLARATIVE})
    return {key: "%s %s" % (names[key], kb(sizes.get(key, 0)))
            for key in COLUMN_ORDER}


def grid_picture(records):
    labels = labels_for(records)
    width = len(COLUMN_ORDER) * COLUMN_W + (len(COLUMN_ORDER) - 1) * COLUMN_GAP
    columns = "".join(
        column(key, labels[key], "grid", i * (COLUMN_W + COLUMN_GAP),
               smil=(key == "smil"))
        for i, key in enumerate(COLUMN_ORDER))
    return ('<svg id="pic-grid" role="img" aria-label="%d columns, one for '
            'each candidate, each playing the same three animations" '
            'viewBox="0 0 %d %d">%s</svg>' % (
                len(COLUMN_ORDER), width, COLUMN_H, columns))


def candidate_picture(records, key):
    labels = labels_for(records)
    return ('<svg id="pic-%s" role="img" aria-label="%s playing the three '
            'animations" viewBox="0 0 %d %d">%s</svg>' % (
                key, html.escape(labels[key]), COLUMN_W, COLUMN_H,
                column(key, labels[key], "card", 0, smil=(key == "smil"))))


# ----- page style and script

def _percent(value):
    return ("%.2f" % (value * 100)).rstrip("0").rstrip(".") + "%"


def page_style():
    rules = [
        '[data-cand="css"] [data-role="band"] { animation: probe-band %.1fs '
        'ease-in-out infinite alternate; }' % (BAND["ms"] / 1000.0),
        '@keyframes probe-band { from { transform: translateX(0); } to { '
        'transform: translateX(%dpx); } }' % BAND["travel"],
        '[data-cand="css"] [data-role="bob"] { animation: probe-bob %.1fs '
        'ease-in-out infinite alternate; }' % (BOB["ms"] / 1000.0),
        '@keyframes probe-bob { from { transform: translateY(0); } to { '
        'transform: translateY(-%dpx); } }' % BOB["rise"],
    ]
    for i in range(3):
        stops = " ".join("%s { opacity: %s; }" % (_percent(t), v)
                         for t, v in CONFIG["looks"][i])
        rules.append('[data-cand="css"] [data-role="look"][data-look="%d"] '
                     '{ animation: probe-look%d %.1fs linear infinite; }'
                     % (i, i, PERIOD_MS / 1000.0))
        rules.append("@keyframes probe-look%d { %s }" % (i, stops))
    slide = CARD["ms"] / float(PERIOD_MS)
    rules += [
        '[data-cand="css"] [data-role="card"] { animation: probe-card %.1fs '
        'linear infinite; }' % (PERIOD_MS / 1000.0),
        '@keyframes probe-card { 0%% { transform: translateX(%dpx); '
        'animation-timing-function: cubic-bezier(.2, .8, .2, 1); } '
        '%s { transform: translateX(0); } 100%% { transform: translateX(0); '
        '} }' % (CARD["from"], _percent(slide)),
        'article[data-card-id="c-overview"] { grid-template-columns: '
        'minmax(0, 1fr); grid-template-areas: "head" "pic" "body"; }',
        'article[data-card-id="c-overview"] .picture svg { max-height: none; }',
    ]
    return "\n".join(rules)


DRIVER_JS = r"""
(function () {
  var CFG = @CONFIG@;
  function role(root, name, look) {
    var selector = '[data-role="' + name + '"]';
    if (look !== undefined) selector += '[data-look="' + look + '"]';
    return root.querySelector(selector);
  }
  function percent(t) { return (Math.round(t * 10000) / 100) + '%'; }
  function at(points, t) {
    for (var i = 1; i < points.length; i += 1) {
      if (t <= points[i][0]) {
        var a = points[i - 1], b = points[i];
        var span = b[0] - a[0];
        return span ? a[1] + (b[1] - a[1]) * (t - a[0]) / span : b[1];
      }
    }
    return points[points.length - 1][1];
  }
  var slide = CFG.card.ms / CFG.period;
  var drivers = {};

  drivers.anime = function (root) {
    var animate = AnimeProbe.animate;
    animate(role(root, 'band'), { translateX: [0, CFG.band.travel],
      duration: CFG.band.ms, ease: 'inOutSine', loop: true, alternate: true });
    animate(role(root, 'bob'), { translateY: [0, -CFG.bob.rise],
      duration: CFG.bob.ms, ease: 'inOutSine', loop: true, alternate: true });
    CFG.looks.forEach(function (points, i) {
      var keyframes = {};
      points.forEach(function (p) { keyframes[percent(p[0])] = { opacity: p[1] }; });
      animate(role(root, 'look', i), { keyframes: keyframes,
        duration: CFG.period, ease: 'linear', loop: true });
    });
    var card = {};
    card['0%'] = { translateX: CFG.card.from };
    card[percent(slide)] = { translateX: 0, ease: 'outQuart' };
    card['100%'] = { translateX: 0 };
    animate(role(root, 'card'), { keyframes: card, duration: CFG.period,
      ease: 'linear', loop: true });
  };

  drivers.motion = function (root) {
    var animate = MotionProbe.animate;
    animate(role(root, 'band'), { x: [0, CFG.band.travel] },
      { duration: CFG.band.ms / 1000, ease: 'easeInOut', repeat: Infinity,
        repeatType: 'reverse' });
    animate(role(root, 'bob'), { y: [0, -CFG.bob.rise] },
      { duration: CFG.bob.ms / 1000, ease: 'easeInOut', repeat: Infinity,
        repeatType: 'reverse' });
    CFG.looks.forEach(function (points, i) {
      animate(role(root, 'look', i),
        { opacity: points.map(function (p) { return p[1]; }) },
        { duration: CFG.period / 1000, ease: 'linear',
          times: points.map(function (p) { return p[0]; }), repeat: Infinity });
    });
    animate(role(root, 'card'), { x: [CFG.card.from, 0, 0] },
      { duration: CFG.period / 1000, times: [0, slide, 1],
        ease: ['easeOut', 'linear'], repeat: Infinity });
  };

  drivers.svgjs = function (root) {
    var S = SVG;
    S(role(root, 'band')).animate({ duration: CFG.band.ms, ease: '<>' })
      .transform({ translateX: CFG.band.travel }).loop(Infinity, true);
    S(role(root, 'bob')).animate({ duration: CFG.bob.ms, ease: '<>' })
      .transform({ translateY: -CFG.bob.rise }).loop(Infinity, true);
    var looks = CFG.looks.map(function (p, i) { return role(root, 'look', i); });
    S(looks[0]).animate({ duration: CFG.period, ease: '-' }).during(function (pos) {
      looks.forEach(function (el, i) {
        el.setAttribute('opacity', at(CFG.looks[i], pos));
      });
    }).loop(Infinity, false);
    var card = S(role(root, 'card'));
    card.transform({ translateX: CFG.card.from });
    card.animate({ duration: CFG.card.ms, ease: '>' })
      .transform({ translateX: 0 })
      .loop(Infinity, false, CFG.period - CFG.card.ms);
  };

  drivers.motionmini = function (root) {
    var animate = MotionMiniProbe.animate;
    animate(role(root, 'band'),
      { transform: ['translateX(0px)', 'translateX(' + CFG.band.travel + 'px)'] },
      { duration: CFG.band.ms / 1000, ease: 'easeInOut', repeat: Infinity,
        repeatType: 'reverse' });
    animate(role(root, 'bob'),
      { transform: ['translateY(0px)', 'translateY(-' + CFG.bob.rise + 'px)'] },
      { duration: CFG.bob.ms / 1000, ease: 'easeInOut', repeat: Infinity,
        repeatType: 'reverse' });
    CFG.looks.forEach(function (points, i) {
      animate(role(root, 'look', i),
        { opacity: points.map(function (p) { return p[1]; }) },
        { duration: CFG.period / 1000, ease: 'linear',
          times: points.map(function (p) { return p[0]; }), repeat: Infinity });
    });
    animate(role(root, 'card'),
      { transform: ['translateX(' + CFG.card.from + 'px)', 'translateX(0px)',
                    'translateX(0px)'] },
      { duration: CFG.period / 1000, times: [0, slide, 1],
        ease: ['easeOut', 'linear'], repeat: Infinity });
  };

  function lookShown(root) {
    for (var i = 0; i < 3; i += 1) {
      var el = role(root, 'look', i);
      if (parseFloat(getComputedStyle(el).opacity) > 0.5) return i;
    }
    return -1;
  }
  function range(values) {
    return Math.max.apply(null, values) - Math.min.apply(null, values);
  }

  var stops = [150, 450, 800, 1200, 1700, 2200, 2800];
  var roots = Array.prototype.slice.call(document.querySelectorAll('[data-cand]'));
  roots.forEach(function (root) {
    var driver = drivers[root.getAttribute('data-cand')];
    try {
      if (driver) driver(root);
      root.setAttribute('data-run', 'started');
    } catch (error) {
      root.setAttribute('data-run', 'error ' + (error && error.message || error));
    }
  });

  var watched = roots.filter(function (root) {
    return root.getAttribute('data-inst') === 'grid' &&
      root.getAttribute('data-run') === 'started';
  });
  var samples = watched.map(function () { return { band: [], card: [], look: [] }; });
  stops.forEach(function (stop, index) {
    setTimeout(function () {
      watched.forEach(function (root, n) {
        samples[n].band.push(role(root, 'band').getBoundingClientRect().left);
        samples[n].card.push(role(root, 'card').getBoundingClientRect().left);
        samples[n].look.push(lookShown(root));
      });
      if (index !== stops.length - 1) return;
      watched.forEach(function (root, n) {
        var s = samples[n], failed = [];
        if (!(range(s.band) > 1)) failed.push('band');
        if (!(range(s.card) > 1)) failed.push('card');
        var shown = s.look.filter(function (v, k) { return v >= 0 && s.look.indexOf(v) === k; });
        if (shown.length < 2) failed.push('looks');
        root.setAttribute('data-run', failed.length ? 'fail ' + failed.join(',') : 'ok');
        root.setAttribute('data-run-detail', JSON.stringify(s));
      });
    }, stop);
  });
})();
"""


def driver_script():
    return DRIVER_JS.replace("@CONFIG@", json.dumps(CONFIG))


def _script_text(text):
    return text.replace("</script", "<\\/script")


def inject(page_text, records, vendor_dir=VENDOR):
    """Add the page style, each library's file and the driver to a built
    review page."""
    scripts = []
    for record in records:
        if record.get("listed_only"):
            continue
        source = (vendor_dir / record["key"] / record["shipped_file"]
                  ).read_text(encoding="utf-8")
        scripts.append('<script data-library="%s">%s</script>' % (
            record["key"], _script_text(source)))
    scripts.append("<script>%s</script>" % _script_text(driver_script()))
    block = "<style id=\"probe-style\">\n%s\n</style>" % page_style()
    if "</head>" not in page_text or "</body>" not in page_text:
        raise RuntimeError("the built page has no head or body to extend")
    page_text = page_text.replace("</head>", block + "\n</head>", 1)
    return page_text.replace("</body>", "\n".join(scripts) + "\n</body>", 1)


# ----- the record and the cards

def record_text(records, measure=None, commit="", branch=""):
    """The page's Markdown record."""
    by_key = {r["key"]: r for r in records if not r.get("listed_only")}
    listed = [r for r in records if r.get("listed_only")]
    results = (measure or {}).get("browser", {})
    lines = [
        "---",
        'title: "SVG animation probe: page record"',
        "type: research",
        "status: draft",
        "confidence: low",
        "area: frontend",
        "tags: [animation, svg, prototype]",
        "created: %s" % TODAY,
        "updated: %s" % TODAY,
        'summary: "Record of the SVG animation probe page: each candidate\'s '
        'version, licence, size and run result, as the page cites it"',
        'git_branch: "%s"' % branch,
        'git_commit: "%s"' % commit,
        'author: "builder agent"',
        "---",
        "",
        "# SVG animation probe",
        "",
    ]
    lines.append(OVERVIEW_LINE)
    lines.append("")
    lines.append("Pass rule: runs from a page opened from disk in the "
                 "browser, the Obsidian webview and the Visual Studio Code webview; "
                 "licence MIT, Apache-2.0 or BSD-3-Clause; adds at most "
                 "%s; the smallest one marked Good wins and a tie goes to "
                 "no library." % kb(SIZE_LIMIT_BYTES))
    lines.append("")
    for key in COLUMN_ORDER:
        record = by_key.get(key)
        name = record["name"] if record else next(
            d["name"] for d in DECLARATIVE if d["key"] == key)
        lines.append("## %s" % name)
        if record:
            lines.append("- Version %s, licence %s." % (
                record["version"], record["licence"]))
            lines.append("- Published file %s; the file the page inlines "
                         "%s (%s)." % (kb(record["published_bytes"]),
                                       kb(record["shipped_bytes"]),
                                       record["shipped_note"]))
        else:
            lines.append("- No library: the browser plays it itself, so it "
                         "adds 0 bytes.")
        if key in results:
            lines.append("- Runs from a page opened from disk in headless "
                         "Chrome: %s." % (
                             "yes" if results[key] == "ok"
                             else "no (%s)" % results[key]))
        else:
            lines.append("- Runs from a page opened from disk in headless "
                         "Chrome: not measured yet.")
        lines.append("- Obsidian and Visual Studio Code webviews: not measured.")
        lines.append("")
    if listed:
        lines.append("## Looked at, not played")
        for r in listed:
            lines.append("- %s %s, licence %s, published file %s." % (
                r["name"], r["version"], r["licence"],
                kb(r["published_bytes"])))
        lines.append("")
    return "\n".join(lines)


def _found_text(key, records, measure):
    by_key = {r["key"]: r for r in records}
    results = (measure or {}).get("browser", {})
    if key in by_key:
        record = by_key[key]
        facts = ("Version %s, licence %s; the published file is %s and the "
                 "file the page inlines is %s (%s)." % (
                     record["version"], record["licence"],
                     kb(record["published_bytes"]),
                     kb(record["shipped_bytes"]), record["shipped_note"]))
    else:
        facts = "No library; it adds 0 bytes."
    if key in results:
        ran = ("It %s from a page opened from disk in headless Chrome." % (
            "runs" if results[key] == "ok"
            else "does not run (%s)" % results[key]))
    else:
        ran = "The run from disk is not measured yet."
    return "%s %s Obsidian and Visual Studio Code webviews are not measured." % (
        facts, ran)


def cards(records, cites, measure):
    by_key = {r["key"]: r for r in records}
    labels = labels_for(records)
    out = [{
        "id": "c-overview", "part": "overview",
        "headline": "You decide which animations the review pages ship "
                    "with, by marking each candidate Good or Bad.",
        "picture": grid_picture(records),
        "text": [
            "Each column plays the same three animations: a band sweeping "
            "along the top edge, the character's three looks, and a card "
            "sliding in.",
            "The three libraries run from a page opened from disk with their "
            "files inlined. CSS and SMIL (the animation markup inside SVG) "
            "need no library. MIT (a licence that allows shipping) is the "
            "licence of every library played here.",
            "Only the browser is measured. The Obsidian and Visual Studio Code "
            "webviews are not measured yet.",
        ],
        "lines": cites["overview"],
    }]
    for key in COLUMN_ORDER:
        record = by_key.get(key)
        if record:
            headline = "%s %s plays all three animations and adds %s." % (
                record["name"], record["version"],
                kb(record["shipped_bytes"]))
            sources = [{"label": "%s on npm" % record["name"],
                        "href": "https://www.npmjs.com/package/%s" %
                        record["package"]}]
        else:
            name = labels[key].split(" ")[0]
            headline = "Plain %s plays all three animations and adds no " \
                       "bytes." % name
            sources = []
        out.append({
            "id": "c-%s" % key, "part": "finding", "headline": headline,
            "picture": candidate_picture(records, key),
            "text": [
                {"label": "What was done",
                 "text": "Played the band, the three looks and the sliding "
                         "card with this candidate."},
                {"label": "What was found",
                 "text": _found_text(key, records, measure)},
                {"label": "Why it matters to this project",
                 "text": "The winner ships inside the plugin with no network "
                         "fetch to the browser bar, the Obsidian add-on and "
                         "the Visual Studio Code extension."},
            ],
            "sources": sources,
            "lines": cites[key],
        })
    return out


# ----- build

def _git(*args):
    done = subprocess.run(["git", *args], cwd=str(REPO), capture_output=True,
                          timeout=60)
    return done.stdout.decode("utf-8", errors="replace").strip()


def write_record(records, measure=None):
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    text = record_text(records, measure,
                       commit=_git("rev-parse", "--short", "HEAD"),
                       branch=_git("branch", "--show-current"))
    RECORD.write_bytes((text + "\n").encode("utf-8"))


def _env():
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["CLAUDE_PROJECT_DIR"] = str(REPO)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _compass(*args):
    return subprocess.run([sys.executable, str(COMPASS), *args],
                          cwd=str(REPO), env=_env(), capture_output=True,
                          timeout=300)


def build_page(records, measure=None):
    """Build the review page from the committed record, inline the libraries
    and run `compass deck check`. The record must be committed first."""
    cites = cited_lines(RECORD.read_text(encoding="utf-8").split("\n"),
                        records)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    listing = SCRATCH / "cards.json"
    listing.write_text(json.dumps({
        "record": RECORD.relative_to(REPO).as_posix(),
        "title": "SVG animation probe",
        "cards": cards(records, cites, measure)}), encoding="utf-8")
    built = _compass("deck", "build", str(listing))
    out = built.stdout.decode("utf-8", errors="replace")
    if built.returncode != 0:
        raise RuntimeError("deck build failed:\n%s%s" % (
            out, built.stderr.decode("utf-8", errors="replace")))
    PAGE.write_text(inject(PAGE.read_text(encoding="utf-8"), records),
                    encoding="utf-8")
    checked = _compass("deck", "check", str(PAGE))
    return out + checked.stdout.decode("utf-8", errors="replace"), \
        checked.returncode


def cited_lines(record_lines, records):
    """The lines each card cites in the record as written: the overview its
    first and third lines, a candidate the bullets under its heading."""
    names = {r["key"]: r["name"] for r in records}
    names.update({d["key"]: d["name"] for d in DECLARATIVE})
    heading = {"## %s" % names[k]: k for k in COLUMN_ORDER}
    cites, current = {}, None
    for number, line in enumerate(record_lines, start=1):
        if line == OVERVIEW_LINE:
            cites["overview"] = "%d,%d" % (number, number + 2)
        if line in heading:
            current = heading[line]
            cites[current] = [number + 1, number + 1]
        elif current and line.startswith("- "):
            cites[current][1] = number
        elif current:
            cites[current] = "%d-%d" % tuple(cites[current])
            current = None
    return cites


# ----- headless Chrome

class _Socket:
    """A minimal WebSocket client for one DevTools page target: text frames
    only, which is all the protocol uses."""

    def __init__(self, url):
        parts = urllib.parse.urlsplit(url)
        self.sock = socket.create_connection((parts.hostname, parts.port),
                                             timeout=30)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
                   "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                   "Sec-WebSocket-Version: 13\r\n\r\n" % (
                       parts.path, parts.hostname, parts.port, key))
        self.sock.sendall(request.encode("ascii"))
        reply = b""
        while b"\r\n\r\n" not in reply:
            reply += self.sock.recv(1)
        if b" 101 " not in reply.split(b"\r\n")[0]:
            raise RuntimeError("DevTools refused the connection")
        self.next_id = 0

    def _read(self, count):
        data = b""
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise RuntimeError("DevTools closed the connection")
            data += chunk
        return data

    def _frame(self):
        payload = b""
        while True:
            first, second = self._read(2)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            payload += self._read(length)
            if first & 0x80:
                return payload

    def call(self, method, params=None):
        self.next_id += 1
        body = json.dumps({"id": self.next_id, "method": method,
                           "params": params or {}}).encode("utf-8")
        header = bytearray([0x81])
        if len(body) < 126:
            header.append(0x80 | len(body))
        elif len(body) < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", len(body))
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", len(body))
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(body))
        self.sock.sendall(bytes(header) + mask + masked)
        while True:
            message = json.loads(self._frame().decode("utf-8"))
            if message.get("id") == self.next_id:
                if "error" in message:
                    raise RuntimeError("DevTools: %s" % message["error"])
                return message.get("result", {})

    def close(self):
        self.sock.close()


def _free_port():
    with socket.socket() as probe_socket:
        probe_socket.bind(("127.0.0.1", 0))
        return probe_socket.getsockname()[1]


def _page_target(port):
    for _ in range(60):
        try:
            targets = json.loads(_get("http://127.0.0.1:%d/json" % port))
            for target in targets:
                if target.get("type") == "page":
                    return target["webSocketDebuggerUrl"]
        except (OSError, ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError("Chrome opened no page")


READ_RUNS = """JSON.stringify(Array.prototype.map.call(
  document.querySelectorAll('svg[data-inst="grid"]'),
  function (el) { return [el.getAttribute('data-cand'),
                          el.getAttribute('data-run')]; }))"""


def measure(page=PAGE):
    """Open the page from disk in headless Chrome and let it run in real
    time. Each grid column writes its own verdict into `data-run`; three
    screenshots show the character's three looks of the same load."""
    if not CHROME.is_file():
        raise RuntimeError("Chrome is not at %s" % CHROME)
    SHOTS.mkdir(parents=True, exist_ok=True)
    profile = SCRATCH / "chrome-profile"
    profile.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    browser = subprocess.Popen(
        [str(CHROME), "--headless=new", "--disable-gpu", "--no-first-run",
         "--window-size=1400,900", "--remote-debugging-port=%d" % port,
         "--user-data-dir=%s" % profile, "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        link = _Socket(_page_target(port))
        link.call("Page.enable")
        link.call("Page.navigate", {"url": page.resolve().as_uri()})
        started = time.time()
        shots = (("working", 0.6), ("done", 2.0), ("waiting", 3.2))
        for label, delay in shots:
            time.sleep(max(0, started + delay - time.time()))
            data = link.call("Page.captureScreenshot",
                             {"format": "png"})["data"]
            (SHOTS / ("grid-%s.png" % label)).write_bytes(
                base64.b64decode(data))
        time.sleep(max(0, started + 4.2 - time.time()))
        runs = link.call("Runtime.evaluate", {
            "expression": READ_RUNS, "returnByValue": True})
        found = dict(json.loads(runs["result"]["value"]))
        version = link.call("Browser.getVersion").get("product", "")
        link.close()
    finally:
        browser.terminate()
        try:
            browser.wait(timeout=20)
        except subprocess.TimeoutExpired:
            browser.kill()
    result = {"chrome": version, "page": page.name, "browser": found,
              "obsidian": "not measured", "visual_studio_code": "not measured"}
    MEASURE_FILE.write_text(json.dumps(result, indent=2) + "\n",
                            encoding="utf-8")
    return result


# ----- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("vendor", "record", "page", "measure"):
        sub.add_parser(name)
    pick = sub.add_parser("choose")
    pick.add_argument("--marks", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "vendor":
            for r in vendor():
                print("%-14s %-8s %-30s published %d" % (
                    r["name"], r["version"], r["licence"],
                    r["published_bytes"]),
                      "shipped %d" % r["shipped_bytes"]
                      if "shipped_bytes" in r else "")
        elif args.command == "record":
            write_record(read_vendor(), read_measure())
            print("wrote %s" % RECORD)
        elif args.command == "page":
            output, code = build_page(read_vendor(), read_measure())
            print(output, end="")
            return code
        elif args.command == "measure":
            print(json.dumps(measure(), indent=2))
        else:
            marks = json.loads(Path(args.marks).read_text(encoding="utf-8"))
            rows = candidate_rows(read_vendor(), read_measure())
            chosen = choose(rows, marks)
            print(chosen or "no library: plain CSS and SMIL")
    except (OSError, ValueError, RuntimeError,
            subprocess.SubprocessError) as exc:
        sys.stderr.write("probe: %s\n" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
