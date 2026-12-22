"""End to end latency of the web review, hop by hop, in a headless browser.

    python latency.py <plugin/cli folder> <runs> [flow,flow...]

Flows: approve, changes, send, note, answer, agent, cold. Prints the median and
p95 of each hop in milliseconds. It starts its own service on a scratch port.
"""
import json, os, statistics, subprocess, sys, threading, time
from pathlib import Path

CLI = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(CLI)); sys.path.insert(0, str(CLI / "tests"))
import review_browser as rb  # noqa: E402
import dirwatch  # noqa: E402

RUNS = int(sys.argv[2])
WHICH = sys.argv[3].split(",") if len(sys.argv) > 3 else ["approve", "changes", "send", "note", "answer", "agent", "cold"]

EPOCH = "performance.timeOrigin+performance.now()"
ARM = """(function(W){var D=W.document;W.__m={};if(W.__armed)return true;W.__armed=true;
var now=function(){return W.performance.timeOrigin+W.performance.now();};
var painted=function(k){W.requestAnimationFrame(function(){var c=new W.MessageChannel();
c.port1.onmessage=function(){if(!W.__m[k])W.__m[k]=now();};c.port2.postMessage(0);});};
D.addEventListener('pointerdown',function(){W.__m={down:now()};},true);
new W.MutationObserver(function(){if(W.__m.down&&!W.__m.seen){W.__m.seen=true;painted('paint');}
if(W.__watch&&D.body&&D.body.innerText.indexOf(W.__watch)>=0){W.__watch=null;painted('shown');}})
.observe(D,{subtree:true,childList:true,attributes:true,characterData:true});return true;})"""

out = {}


def add(flow, hop, ms):
    out.setdefault((flow, hop), []).append(ms)


class Files:
    """The times the files of the review folder changed."""

    def __init__(self, folder):
        self.seen = []
        self.watch = dirwatch.FolderWatch()
        self.watch.add(folder)
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.watch.closed:
            for _, name in self.watch.wait(1):
                self.seen.append((time.time() * 1000, name or ""))

    def first(self, after, match, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            for at, name in list(self.seen):
                if at >= after and match(name):
                    return at
            time.sleep(0.002)
        return None


class Waiter:
    def __init__(self, project, rid):
        self.lines = []
        self.done = None
        self.p = project.start_wait(rid)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.p.stdout:
            self.lines.append((time.time() * 1000, line))
        self.p.wait()
        self.done = time.time() * 1000

    def first(self, start, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            for at, line in list(self.lines):
                if line.startswith(start) and not line.startswith("waiting:"):
                    return at
            time.sleep(0.002)
        return None

    def kill(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()


def measure_click(s, files, flow, in_frame, press, match, waiter_start=None):
    b = s.browser
    b.eval(ARM + "(window)")
    b.eval("(" + ARM + ")(F)", frame=True)
    s.browser.eval("window.__m={}")
    s.browser.eval("(F.__m={})", frame=True)
    waiter = Waiter(s.project, s.review_id) if waiter_start else None
    if waiter:
        time.sleep(0.7)
    press()
    w = "F" if in_frame else "window"
    b.wait(f"{w}.__m && {w}.__m.paint", frame=in_frame, seconds=5)
    m = b.eval(f"{w}.__m", frame=in_frame)
    add(flow, "a click to feedback painted", m["paint"] - m["down"])
    disk = files.first(m["down"] - 1, match)
    if disk:
        add(flow, "b click to file on disk", disk - m["down"])
        if disk - m["down"] > 500:
            print("slow", flow, round(disk - m["down"]), "ms: the browser saw",
                  b.eval("JSON.stringify(performance.getEntriesByType('resource').slice(-4).map(function(e){"
                         "return [e.name.split('/').pop().slice(0,20),Math.round(e.startTime),"
                         "Math.round(e.requestStart),Math.round(e.responseStart),Math.round(e.duration)];}))",
                         frame=in_frame), file=sys.stderr, flush=True)
    if waiter:
        printed = waiter.first(waiter_start)
        if printed:
            add(flow, "b2 click to --wait printed", printed - m["down"])
            add(flow, "c file on disk to --wait printed", printed - disk)
        else:
            print("no print", flow, waiter.lines)
        end = time.time() + 10
        while waiter.done is None and time.time() < end:
            time.sleep(0.005)
        if waiter.done and printed:
            add(flow, "c2 --wait printed to exited", waiter.done - printed)
        waiter.kill()


def main():
    project = rb.GardenProject()
    import tempfile
    browser = rb.HeadlessBrowser(rb.find_chrome(), tempfile.mkdtemp(prefix="lat-browser-", dir=project.base))
    try:
        project.build_page(rb.compost_cards())
        s = rb.ReviewSession(project, browser)
        files = Files(project.vault / "tmp" / "review")
        ids = [s.review_id]

        def new_review(plain=False):
            for rid in ids:
                project.compass("review", "--cancel", rid, check=False)
            s.review_id = project.request_review((rb.COMPOST_RECORD_REL, rb.COMPOST_PAGE_REL) if plain
                                                 else (rb.RECORD_REL, rb.PAGE_REL))
            ids[:] = [s.review_id]
            s.request = json.loads((project.vault / "tmp" / "review" / f"{s.review_id}.request.json").read_text())
            s.url = project.bar_url(s.review_id)
            browser.open("about:blank")
            s.open_bar()
            time.sleep(0.6)

        for run in range(RUNS):
            if "approve" in WHICH:
                new_review(True)
                measure_click(s, files, "Approve", False, lambda: s.press_bar_button("approve"),
                              lambda n: n.startswith(s.review_id + ".verdict"), "{")
            if "changes" in WHICH:
                new_review(True)
                s.type_in_bar("Keep the path clear.")
                measure_click(s, files, "Needs changes", False, lambda: s.press_bar_button("changes"),
                              lambda n: n.startswith(s.review_id + ".verdict"), "{")
            if "send" in WHICH:
                new_review()
                s.draw_note("pic-overview", "Tall plants also shade the path.")
                time.sleep(0.6)
                measure_click(s, files, "Send", True, s.send,
                              lambda n: n.startswith(s.review_id + ".send."), "sent")
            if "note" in WHICH:
                new_review()
                s.draw_note("pic-overview", "Tall plants also shade the path.")
                time.sleep(0.8)
                measure_click(s, files, "Note save", True, lambda: s.press_frame_button("Add message"),
                              lambda n: n.startswith(s.review_id + ".notes."))
            if "answer" in WHICH:
                new_review()
                s.go_to_card("c-question")
                measure_click(s, files, "Answer", True, lambda: press_choice(s),
                              lambda n: n.startswith(s.review_id + ".notes."))
            if "agent" in WHICH:
                new_review()
                s.draw_note("pic-overview", "Tall plants also shade the path.")
                s.start_wait()
                s.send()
                s.wait_output()
                time.sleep(0.8)
                agent_writes(s, files, run)
            if "cold" in WHICH:
                cold(s, files, ids, run)
            print("run", run, "done", file=sys.stderr, flush=True)
    finally:
        browser.close()
        project.stop_service()
        time.sleep(0.3)
        project.remove()
    print(f"{'flow':14} {'hop':44} {'n':>3} {'median':>8} {'p95':>8}")
    for (flow, hop), v in sorted(out.items()):
        v = sorted(v)
        print(f"{flow:14} {hop:44} {len(v):3} {statistics.median(v):8.1f} {v[min(len(v)-1, int(0.95*len(v)))]:8.1f}")


def press_choice(s):
    rect = s.frame_eval("(function(){var e=Array.from(D.querySelectorAll('section.slide.on button,section.slide.on label'))"
                        ".find(function(x){return x.textContent.trim()==='Yes'&&x.offsetParent!==null;});if(!e)return null;"
                        "e.scrollIntoView({block:'center'});var r=e.getBoundingClientRect();return [r.left,r.top,r.width,r.height];})()")
    x, y, w, h = s.to_screen(rect)
    s.browser.click(x + w / 2, y + h / 2)


def shown(s, files, flow, words, run_command, file_match, in_frame=True):
    b = s.browser
    b.eval("(" + ARM + ")(window)")
    b.eval("(" + ARM + ")(F)", frame=True)
    target = "F" if in_frame else "window"
    b.eval(f"(function(W){{W.__m={{}};W.__watch={json.dumps(words)};return true;}})({target})", frame=in_frame)
    t0 = time.time() * 1000
    run_command()
    returned = time.time() * 1000
    m = b.wait("window.__m && window.__m.shown" if not in_frame else "F.__m && F.__m.shown", frame=in_frame,
               seconds=10, what=words)
    disk = files.first(t0 - 1, file_match)
    add(flow, "d0 command start to file on disk", disk - t0)
    add(flow, "d file on disk to page shows it", m - disk)
    add(flow, "d1 command start to page shows it", m - t0)
    add(flow, "d2 command start to command exit", returned - t0)


def agent_writes(s, files, run):
    rid = s.review_id
    p = s.project
    mine = lambda n: n.startswith(rid + ".")  # noqa: E731
    shown(s, files, "--progress", f"Reading your note {run}",
          lambda: p.compass("review", "--progress", rid, "working", f"Reading your note {run}"),
          lambda n: n.startswith(rid + ".") and not n.endswith((".tmp", ".lock")), in_frame=False)
    shown(s, files, "--reply", f"The path stays clear {run}.",
          lambda: p.compass("review", "--reply", rid, "n1", f"The path stays clear {run}."),
          lambda n: n.startswith(rid + ".notes.") and n.endswith(".json"))
    # A rebuilt page: the frame is swapped, so the new document is looked for.
    finding = f"Tall plants on the north side shaded 1 of {12 + run} beds in the morning."
    p.write_record(rb.RECORD_V1.replace(rb.FINDING_V1, finding))
    p.commit_all("revise")
    cards = json.loads(p.compass("deck", "cards", rb.PAGE_REL).stdout)
    cards["cards"] = rb.garden_cards(finding)["cards"]
    path = p.write_cards(cards)
    page = p.root / rb.PAGE_REL
    p.compass("review", "--progress", rid, "done", "Ready")
    time.sleep(0.8)
    s.browser.eval("(F.__old=1)", frame=True)
    t0 = time.time() * 1000
    p.compass("deck", "build", str(path), "--since", s.request["commit"])
    written = files_page = page.stat().st_mtime_ns / 1e6
    s.browser.wait("!F.__old && D.body.innerHTML.indexOf(%s)>=0 && !!D.querySelector('.cn-mode')"
                   % json.dumps(finding), frame=True, seconds=15)
    seen_at = time.time() * 1000
    at = s.browser.eval("(F.performance.timeOrigin+F.performance.getEntriesByType('navigation')[0].domContentLoadedEventEnd)",
                        frame=True)
    add("page rebuild", "d0 command start to file on disk", written - t0)
    add("page rebuild", "d file on disk to new page loaded", at - written)
    add("page rebuild", "d1 command start to page shows it", at - t0)
    p.write_record(rb.RECORD_V1)
    p.commit_all("restore")
    p.compass("deck", "build", str(p.write_cards(rb.garden_cards())))
    p.commit_all("restore the page")


def cold(s, files, ids, run):
    p = s.project
    for mode in ("service running", "no service"):
        # The page leaves first, so the service holds no page that is on its way out.
        s.browser.open("about:blank")
        for rid in ids:
            p.compass("review", "--cancel", rid, check=False)
        if mode == "no service":
            p.stop_service()
            p.stopped = False
        t0 = time.time() * 1000
        env = dict(p.env, COMPASS_REVIEW_PORT=str(p.port))
        done = subprocess.run([sys.executable, str(rb.COMPASS), "review", rb.RECORD_REL, rb.PAGE_REL, "--title", rb.TITLE,
                               "--no-wait"], cwd=p.root, capture_output=True, text=True, env=env)
        t1 = time.time() * 1000
        rid = done.stdout.split()[1]
        ids[:] = [rid]
        s.review_id = rid
        if mode == "no service":
            info = json.loads((p.vault / "tmp" / "review" / "serve.json").read_text())
            p.port, p.secret = info["port"], info["secret"]
        import reviewserve
        url = f"http://127.0.0.1:{p.port}/r/{rid}/{reviewserve.token_for(p.secret, rid)}"
        s.browser.link.call("Page.navigate", {"url": url})
        end = time.time() + 15
        while time.time() < end:
            try:
                if s.browser.eval("!!(D&&D.querySelector('.cn-mode'))", frame=True):
                    break
            except RuntimeError:
                pass
            time.sleep(0.003)
        t2 = time.time() * 1000
        if not done.stdout.startswith("requested"):
            raise AssertionError(done.stdout + done.stderr)
        if t2 - t0 > 10000:
            print("DEBUG", url, s.browser.eval("document.documentElement.outerHTML.slice(0,200)+'|'+document.querySelectorAll('iframe').length"),
                  s.browser.eval("(D.body||{}).innerHTML.slice(0,300)", frame=True))
        add(f"cold ({mode})", "e compass review command", t1 - t0)
        add(f"cold ({mode})", "e navigate to page drawn", t2 - t1)
        add(f"cold ({mode})", "e total", t2 - t0)


main()
