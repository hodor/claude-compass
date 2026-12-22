"""Pages of the animation engine trial.

A page is PLAN-043's deck page for one card (`decklib.build_page`, so the page
holds the card's still picture), with the animation put in afterwards: the
engine's code as a plain script inside the page, a mount element on the card,
the page runtime (`candidates/runtime.js`) and the script the agent wrote.
The deck builder takes only SVG or PNG pictures, so the animation is added to
the built page; `compass deck check` runs on the result and its problems are
recorded, since they are what the deck builder must learn to accept.

Everything is written under the work folder (`--work`):

    node_modules/           the engines' packages (npm, installed once)
    engines/<name>.js       one plain script per engine, and its licence file
    projects/<content>/     a git project holding the content's record and card page
    pages/<engine>/<content>-r<run>.html   the pages
"""

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TRIAL = Path(__file__).resolve().parent
CLI = TRIAL.parents[1] / "plugin" / "cli"
sys.path.insert(0, str(CLI))

import decklib  # noqa: E402

CONTENT_IDS = ("process", "change", "flow")
SCRIPT_END = re.compile(r"</(script)", re.IGNORECASE)
STYLE = """<style id="compass-motion-style">
.compass-motion{position:relative;width:960px;max-width:100%;aspect-ratio:16/9;background:#11151c;border-radius:8px;overflow:hidden}
.compass-motion svg,.compass-motion canvas,.compass-motion video{width:100%;height:100%;display:block}
.motion-controls{display:flex;gap:8px;margin:8px 0}
.motion-controls button{font:600 16px system-ui,sans-serif;color:#e8edf5;background:#1c2330;border:1px solid #3a475c;border-radius:6px;padding:6px 14px;cursor:pointer}
</style>"""

ENGINES = {
    "waapi": {"scripts": [], "glue": None},
    "lottie": {"scripts": ["node_modules/lottie-web/build/player/lottie_svg.min.js"], "glue": None,
               "licence": "node_modules/lottie-web/LICENSE.md"},
    "theatre": {"scripts": ["engines/theatre.js"], "glue": None, "licence": "node_modules/@theatre/core/LICENSE"},
    "motion-canvas": {"scripts": ["engines/motion-canvas.js"], "glue": "glue-scene.js",
                      "licence": "node_modules/@motion-canvas/core/LICENSE"},
    "revideo": {"scripts": ["engines/revideo.js"], "glue": "glue-scene.js",
                "licence": "node_modules/@revideo/core/LICENSE"},
}
ENGINE_ENTRIES = {
    "theatre": 'import * as Theatre from "@theatre/core";\nwindow.Theatre = Theatre;\n',
    "motion-canvas": ('import * as core from "@motion-canvas/core";\nimport * as twod from "@motion-canvas/2d";\n'
                      'import "@motion-canvas/player";\n'
                      'window.MC = { core: core, twod: twod, playerTag: "motion-canvas-player" };\n'),
    "revideo": ('import * as core from "@revideo/core";\nimport * as twod from "@revideo/2d";\n'
                'import "@revideo/player";\n'
                'window.MC = { core: core, twod: twod, playerTag: "revideo-player" };\n'),
}
GIT_IDENTITY = ["-c", "user.email=trial@example.test", "-c", "user.name=trial"]


class BuildError(Exception):
    """A page that did not build; the message is what an agent repairs from."""


def load_content(content_id):
    return json.loads((TRIAL / "contents" / f"{content_id}.json").read_text(encoding="utf-8"))


def load_candidate(name):
    return json.loads((TRIAL / "candidates" / name / "meta.json").read_text(encoding="utf-8"))


def script_safe(source):
    """Source text safe inside a script element."""
    return SCRIPT_END.sub(r"<\\/\1", source)


def bundle_engines(work):
    """Write `engines/<name>.js` for the engines that need a bundle. Returns
    the byte size of each."""
    work = Path(work)
    sizes = {}
    (work / "engines" / "src").mkdir(parents=True, exist_ok=True)
    for name, entry_text in ENGINE_ENTRIES.items():
        entry = work / "engines" / "src" / f"{name}.entry.js"
        entry.write_text(entry_text, encoding="utf-8")
        out = work / "engines" / f"{name}.js"
        done = subprocess.run(
            ["node", str(TRIAL / "bundle_engine.mjs"), "--work", str(work), "--entry", str(entry), "--out", str(out)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            raise BuildError(f"bundling {name} failed: {done.stderr.strip()[-600:]}")
        sizes[name] = out.stat().st_size
    return sizes


def engine_bytes(work, name):
    """Bytes the engine adds to a page, and the files that make them."""
    spec = ENGINES[name]
    files = [Path(work) / relative for relative in spec["scripts"]]
    if spec["glue"]:
        files.append(TRIAL / "candidates" / spec["glue"])
    return sum(path.stat().st_size for path in files if path.exists())


def read_licence(work, name):
    """The licence of an engine as its own files state it: the licence field
    of its package and the first line of its licence file."""
    meta = load_candidate(name)
    package = meta.get("package")
    if not package:
        return {"license": meta["license"], "source": "browser built-in; no package"}
    if name == "manim":
        import renderlib

        folders = sorted((renderlib.find_render_venv() / "Lib" / "site-packages").glob("manim-*.dist-info"))
        if not folders:
            return {"license": None, "source": "manim is not installed in the tool folder"}
        declared = None
        for line in (folders[0] / "METADATA").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith(("License-Expression:", "License:")):
                declared = line.split(":", 1)[1].strip()
                break
        files = [f for f in sorted(folders[0].rglob("LICENSE*")) if f.is_file()]
        source = f"{folders[0].name}/METADATA"
    else:
        folder = Path(work) / "node_modules" / package
        package_json = folder / "package.json"
        declared = json.loads(package_json.read_text(encoding="utf-8")).get("license") if package_json.exists() else None
        files = [f for f in sorted(folder.glob("LICENSE*")) + sorted(folder.glob("LICENCE*")) if f.is_file()]
        source = f"{package}/package.json"
    first = None
    if files:
        for line in files[0].read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                first = line.strip()
                break
    return {"license": declared, "source": source, "licence_file": files[0].name if files else None,
            "licence_file_first_line": first}


def run_git(folder, *args):
    done = subprocess.run(["git", *GIT_IDENTITY, *args], cwd=folder, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise BuildError(f"git {' '.join(args)} failed: {done.stderr.strip()}")
    return done.stdout


def card_for(content, still_svg):
    record = content["record"]
    first, last = (int(n) for n in content["lines"].split("-"))
    text = [line for line in record[first - 1:last]]
    return {"id": f"c-{content['id']}", "part": "overview", "headline": content["headline"],
            "picture": still_svg, "text": text, "lines": content["lines"], "sources": []}


def build_base_page(work, content_id, still_svg):
    """Build the deck page of a content with its still picture. Returns the
    page path; raises BuildError holding the deck check's problems."""
    content = load_content(content_id)
    project = Path(work) / "projects" / content_id
    (project / ".compass").mkdir(parents=True, exist_ok=True)
    if not (project / ".git").exists():
        run_git(project, "init", "-q", ".")
        run_git(project, "config", "core.autocrlf", "false")
    record = project / ".compass" / f"{content_id}.md"
    text = "\n".join(content["record"]) + "\n"
    if not record.exists() or record.read_text(encoding="utf-8") != text:
        record.write_text(text, encoding="utf-8", newline="\n")
        run_git(project, "add", ".")
        run_git(project, "commit", "-q", "-m", "record")
    cards = {"record": f".compass/{content_id}.md", "title": content["title"], "cards": [card_for(content, still_svg)]}
    cards_file = project / "cards.json"
    cards_file.write_text(json.dumps(cards), encoding="utf-8")
    previous = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(project)
    cwd = os.getcwd()
    os.chdir(project)
    try:
        try:
            result = decklib.build_page(str(cards_file))
        except decklib.DeckError as error:
            raise BuildError(f"the still picture did not build into a page: {error}")
    finally:
        os.chdir(cwd)
        if previous is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = previous
    if result["problems"]:
        raise BuildError("the deck check found: " + "; ".join(result["problems"]))
    return project / result["page"]


def assemble_page(work, engine, content_id, run, base_page, code=None, video=None):
    """Write the page of `engine` for a content: the base page with the mount
    element, the runtime, the engine and the agent's `code` (or the rendered
    `video` file for the video baseline). Returns the path."""
    work = Path(work)
    html = Path(base_page).read_text(encoding="utf-8")
    mount = '<div id="compass-motion-root" class="compass-motion"></div>'
    if video is not None:
        data = base64.b64encode(Path(video).read_bytes()).decode("ascii")
        mount = ('<div id="compass-motion-root" class="compass-motion"><video id="motion-video" muted playsinline '
                 f'preload="auto" src="data:video/mp4;base64,{data}"></video></div>')
    picture = re.search(r'<div class="picture">.*?</svg></div>', html, re.DOTALL)
    if not picture:
        raise BuildError("the base page holds no picture to put the animation beside")
    html = html[:picture.end() - len("</div>")] + mount + html[picture.end() - len("</div>"):]
    html = html.replace("</head>", STYLE + "</head>", 1)
    scripts = [(TRIAL / "candidates" / "runtime.js").read_text(encoding="utf-8")]
    if engine != "manim":
        spec = ENGINES[engine]
        for relative in spec["scripts"]:
            scripts.append((work / relative).read_text(encoding="utf-8"))
        if spec["glue"]:
            scripts.append((TRIAL / "candidates" / spec["glue"]).read_text(encoding="utf-8"))
        scripts.append(code or "")
    else:
        scripts.append(VIDEO_GLUE)
    tail = "".join(f"<script>{script_safe(source)}</script>" for source in scripts)
    end = html.rindex("</body>")
    html = html[:end] + tail + html[end:]
    out = work / "pages" / engine / f"{content_id}-r{run}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8", newline="\n")
    return out


VIDEO_GLUE = """
(function () {
  var video = document.getElementById("motion-video");
  if (!video) { window.__motion.errors.push("the page holds no video"); return; }
  function ready() {
    CompassMotion.register({
      play: function () { return video.play(); },
      pause: function () { video.pause(); },
      replay: function () { video.currentTime = 0; return video.play(); },
      end: function () { video.pause(); video.currentTime = video.duration || 1e9; }
    });
  }
  if (video.readyState >= 2) ready(); else video.addEventListener("loadeddata", ready, { once: true });
  video.addEventListener("error", function () { window.__motion.errors.push("the video did not load"); });
})();
"""


def build_served_page(work, page):
    """The page with PLAN-043's note layer in it, as the review service serves
    it, written beside the page as `<name>.served.html`."""
    import hashlib

    import reviewserve

    page = Path(page)
    page_bytes = page.read_bytes()
    layer = "\n".join(path.read_text(encoding="utf-8") for path in (
        reviewserve.MACHINE_FILE, reviewserve.LAYER_FILE, reviewserve.WIDGETS_FILE, reviewserve.CHARACTER_FILE))
    state = {"saved": {"notes": [], "draft": "", "draft_note": None, "drafts": {}, "status": None, "tour": [],
                       "tour_plan": [], "answers": {}, "widgets": []},
             "sends": 0, "seen_round": 0, "document": 0, "page": hashlib.sha256(page_bytes).hexdigest()}
    text = reviewserve.build_page(page_bytes.decode("utf-8", errors="replace"), layer, state)
    out = page.with_name(page.stem + ".served.html")
    out.write_text(text, encoding="utf-8", newline="\n")
    return out


def check_deck(page, work=None, content_id=None):
    """The problems and warnings `compass deck check` reports for a page. The
    page is checked from a copy beside its record, since the check reads the
    record next to the page."""
    if work is not None and content_id is not None:
        beside = Path(work) / "projects" / content_id / ".compass" / f"_check-{Path(page).stem}-{Path(page).parent.name}.html"
        shutil.copyfile(page, beside)
        page = beside
    result = decklib.check_page(page)
    return {"problems": result["problems"], "warnings": result["warnings"], "size": result["size"]}


def probe_check(work, page, timeout=90):
    """Load a page headless and return `{"registered", "errors"}`; the probe
    reads `window.__motion`. Errors are what an agent repairs from."""
    done = subprocess.run(
        ["node", str(TRIAL / "play_probe.mjs"), "--work", str(work), "--check", str(page)],
        capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
        env={**os.environ, "COMPASS_NO_LAUNCH": "1"})
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"registered": False, "errors": [f"the probe did not answer: {done.stderr.strip()[-400:]}"]}


def build_and_check(work, engine, content_id, run, base_page, code=None, video=None):
    """Assemble a page and load it. Returns `{"page", "ok", "error",
    "page_bytes", "deck"}`."""
    if code is not None:
        try:
            syntax = subprocess.run(["node", "--check", "-"], input=code, capture_output=True, text=True)
        except OSError as error:
            syntax = None
            syntax_error = str(error)
        if syntax is not None and syntax.returncode != 0 and engine != "manim":
            message = syntax.stderr.strip().splitlines()
            return {"page": None, "ok": False, "error": "syntax error: " + " | ".join(message[:4])[:500],
                    "page_bytes": None, "deck": None}
    page = assemble_page(work, engine, content_id, run, base_page, code=code, video=video)
    deck = check_deck(page, work, content_id)
    loaded = probe_check(work, page)
    errors = list(loaded.get("errors", []))
    if not loaded.get("registered") and not errors:
        errors.append("the script never called CompassMotion.register")
    return {"page": str(page), "ok": not errors, "error": "; ".join(errors)[:800] if errors else None,
            "page_bytes": page.stat().st_size, "deck": deck}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the pages of the engine trial.")
    parser.add_argument("--work", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("engines", help="bundle the engines that need a bundle and print their sizes")
    sub.add_parser("licences", help="print the licence each engine's own files state")
    page = sub.add_parser("page", help="build one page")
    page.add_argument("--engine", required=True)
    page.add_argument("--content", required=True)
    page.add_argument("--run", type=int, default=1)
    page.add_argument("--still", required=True, help="file holding the still picture SVG")
    page.add_argument("--code", help="file holding the animation script")
    page.add_argument("--video", help="file holding the rendered video")
    args = parser.parse_args(argv)
    if args.command == "engines":
        print(json.dumps(bundle_engines(args.work), indent=2))
    elif args.command == "licences":
        print(json.dumps({name: read_licence(args.work, name) for name in sorted(ENGINES) + ["manim"]}, indent=2))
    else:
        still = Path(args.still).read_text(encoding="utf-8").strip()
        base = build_base_page(args.work, args.content, still)
        code = Path(args.code).read_text(encoding="utf-8") if args.code else None
        result = build_and_check(args.work, args.engine, args.content, args.run, base, code=code, video=args.video)
        print(json.dumps(result, indent=2))
        return 0 if result["ok"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
