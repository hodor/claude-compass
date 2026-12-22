"""Measure every page `write_animation.py` built and write the records `score.py` judges.

For each candidate and content the first run that built is opened headless in
both hosts (`play_probe.mjs`): the page opened from disk, and the page with
PLAN-043's note layer served from 127.0.0.1. The records join those
measurements with the writing record (tokens and rounds per run), the tokens of
the still pictures, the bytes each engine adds, the problems `compass deck
check` reports and the licence each engine's own files state.

    python measure_all.py --work <folder>

Writes `<work>/results/records.json` and `<work>/results/answer.json`.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

TRIAL = Path(__file__).resolve().parent
sys.path.insert(0, str(TRIAL))

import build_pages  # noqa: E402
import score  # noqa: E402

EDITOR_ONLY = ("rive",)


def seconds_of(content_id):
    content = build_pages.load_content(content_id)
    return len(content["steps"]) * content["seconds_per_step"]


def run_probe(work, page, host, content_id, served=None):
    command = ["node", str(TRIAL / "play_probe.mjs"), "--work", str(work), "--page", str(page), "--host", host,
               "--content", content_id, "--seconds", str(seconds_of(content_id))]
    if served:
        command += ["--served", str(served)]
    done = subprocess.run(command, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    try:
        return json.loads(done.stdout)
    except ValueError:
        return {"opens": False, "network_requests": 0, "plays": False, "replays": False, "pauses": False,
                "error": (done.stderr or done.stdout)[-400:]}


def record_for(work, name, writing, stills, licences):
    meta = build_pages.load_candidate(name)
    record = {"engine": name, "kind": "rendered" if meta["kind"] == "video" else "engine", "name": meta["name"], "license": (licences.get(name) or {}).get("license"),
              "licence_detail": licences.get(name), "open_source": meta["open_source"],
              "editor_only": meta["editor_only"], "hosts": {"file": {}, "served": {}}, "note": {}, "writing": {},
              "still_tokens": stills, "pages": {}}
    if meta["editor_only"]:
        return record
    record["engine_bytes"] = build_pages.engine_bytes(work, name) if name in build_pages.ENGINES else None
    for content_id, runs in (writing.get(name) or {}).items():
        record["writing"][content_id] = [
            {"built": bool(run and run.get("built")), "rounds": (run or {}).get("rounds", [])} for run in runs]
        chosen = next((run for run in runs if run and run.get("built")), None)
        if chosen is None:
            continue
        page = chosen["page"]
        served = build_pages.build_served_page(work, page)
        on_file = run_probe(work, page, "file", content_id)
        on_served = run_probe(work, page, "served", content_id, served)
        keys = ("opens", "network_requests", "plays", "replays", "pauses", "first_frame_seconds",
                "reduced_motion_last_step")
        record["hosts"]["file"][content_id] = {key: on_file.get(key) for key in keys}
        record["hosts"]["served"][content_id] = {key: on_served.get(key) for key in keys}
        note = on_served.get("note") or {}
        record["note"][content_id] = {"saves": bool(note.get("saves")), "stays_on_card": bool(note.get("stays_on_card")),
                                      "stays_on_moving_element": note.get("stays_on_moving_element")}
        record["pages"][content_id] = {"page": page, "page_bytes": chosen.get("page_bytes"),
                                       "deck_problems": (chosen.get("deck") or {}).get("problems"),
                                       "deck_warnings": (chosen.get("deck") or {}).get("warnings"),
                                       "video_bytes": chosen.get("video_bytes"),
                                       "file_errors": on_file.get("errors"), "served_errors": on_served.get("errors"),
                                       "network_urls": on_file.get("network_urls") or on_served.get("network_urls")}
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measure the built pages of the engine trial.")
    parser.add_argument("--work", required=True)
    args = parser.parse_args(argv)
    work = Path(args.work)
    results = work / "results"
    writing = json.loads((results / "writing.json").read_text(encoding="utf-8"))
    stills = json.loads((results / "stills.json").read_text(encoding="utf-8"))["tokens"]
    names = [*writing, *EDITOR_ONLY]
    licences = {name: build_pages.read_licence(work, name) for name in names}
    records = []
    for name in names:
        records.append(record_for(work, name, writing, stills, licences))
        print(f"measured {name}", flush=True)
    (results / "records.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    report = {"rule": score.PASS_RULE, "judgements": [score.judge_engine(r) for r in records],
              "answer": score.pick_answer(records)}
    (results / "answer.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["answer"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
