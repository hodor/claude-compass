"""The requests a review bar makes over some seconds, on a copy of a review.

    python bar_requests.py <plugin/cli folder> <.compass folder> <review id> <seconds>
"""
import json, os, sys, time, tempfile, shutil
from pathlib import Path
CLI = Path(sys.argv[1]).resolve(); sys.path.insert(0, str(CLI)); sys.path.insert(0, str(CLI/"tests"))
import review_browser as rb, reviewserve
SRC = sys.argv[2]; RID = sys.argv[3]; SECONDS = float(sys.argv[4])
project = rb.GardenProject()
browser = None
try:
    req = json.loads((Path(SRC)/"tmp/review"/f"{RID}.request.json").read_text(encoding="utf-8"))
    for f in [x["file"] for x in req["files"]]:
        dst = project.vault/f; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(Path(SRC)/f, dst)
    project.commit_all("copy")
    (project.vault/"tmp/review").mkdir(parents=True, exist_ok=True)
    for p in (Path(SRC)/"tmp/review").glob(RID+".*"):
        shutil.copy2(p, project.vault/"tmp/review"/p.name)
    log = []
    orig = reviewserve.Handler.handle
    def handle(self):
        log.append((time.time(), self.command, self.path.split("?")[0].split("/")[-1][:8] + ("?" + self.path.split("?")[1][-40:] if "?" in self.path else ""), self.path.count("/")))
        return orig(self)
    reviewserve.Handler.handle = handle
    service = reviewserve.Service(project.vault, port=rb.free_port()); service.start()
    browser = rb.HeadlessBrowser(rb.find_chrome(), tempfile.mkdtemp(prefix="b-", dir=project.base))
    t0 = time.time()
    browser.open(f"http://127.0.0.1:{service.port}/r/{RID}/{reviewserve.token_for(service.secret, RID)}")
    time.sleep(SECONDS)
    print("banner", browser.eval("(document.querySelector('.review-state')||{}).outerHTML"))
    for at, verb, tail, depth in log[:60]:
        print(f"{at-t0:7.2f} {verb} depth={depth} {tail}")
    print("total requests", len(log))
    service.stop()
finally:
    if browser: browser.close()
    project.remove()
