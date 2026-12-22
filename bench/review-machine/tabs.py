"""Many tabs of one project in a headless browser: whether each draws its
review and gets a live update.

    python tabs.py [--tabs N] [--check]

It builds a project with N waiting reviews, runs `compass review --serve` in
it, opens each review in a tab of its own, then writes one more review and
waits for every tab's "Waiting on you" list to count it. `--check` exits 1
unless every tab drew and got the update.
"""

import argparse
import statistics
import sys
import time

import make_projects
import measure

TAB_DRAW_SECONDS = 8
UPDATE_SECONDS = 10
DEFAULT_TABS = 50


def run(tabs, env):
    """`{"tabs", "drawn", "updated", "draw_ms"}` of `tabs` tabs of one project;
    `updated` counts the tabs that drew and then showed the new review, and
    `draw_ms` is the median over the tabs that drew, None when none did."""
    import review_browser
    folder = measure.SCRATCH / "tabs"
    make_projects.remove_scratch(folder)
    project = make_projects.Project(folder, "orchard", make_projects.read_page_source())
    built = project.build(tabs, 0)
    services, opened, drawn, taken = [], [], [], []
    try:
        services.append(measure.start_service(built["path"], measure.TABS_PORT, env))
        measure.wait_list(services[0], built)
        browser = measure.open_browser()
        try:
            for number, review_id in enumerate(built["waiting"]):
                tab = browser if number == 0 else review_browser.open_tab(browser)
                opened.append(tab)
                url = measure.review_url(services[0], review_id)
                begin = time.perf_counter()
                tab.eval(f"setTimeout(function(){{location.href={url!r}}},0)")
                if not measure.is_drawn(tab, measure.DRAWN, TAB_DRAW_SECONDS, frame=True):
                    continue
                drawn.append(tab)
                taken.append((time.perf_counter() - begin) * 1000)
                print(f"  tab {number + 1}: drawn in {taken[-1]:.0f} ms", flush=True)
            project.add_waiting(0)
            counted = ("(document.querySelector('.waiting-on-you') || {getAttribute: function () {}})"
                       f".getAttribute('data-count') === '{tabs}'")
            deadline = time.monotonic() + UPDATE_SECONDS
            behind = list(drawn)
            while behind and time.monotonic() < deadline:
                behind = [tab for tab in behind if not tab.eval(counted)]
                time.sleep(0.05)
        finally:
            for tab in opened[1:]:
                tab.close()
            browser.close()
    finally:
        measure.stop_services(services)
    return {"tabs": tabs, "drawn": len(drawn), "updated": len(drawn) - len(behind),
            "draw_ms": statistics.median(taken) if taken else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Open many tabs of one project's reviews.")
    parser.add_argument("--tabs", type=int, default=DEFAULT_TABS)
    parser.add_argument("--check", action="store_true", help="exit 1 unless every tab draws and updates")
    args = parser.parse_args(argv)
    if args.tabs < 1:
        parser.error("--tabs is at least 1")
    found = run(args.tabs, measure.use_scratch())
    print(f"{found['tabs']} tabs: {found['drawn']} drew, {found['updated']} got a live update")
    return 1 if args.check and min(found["drawn"], found["updated"]) < args.tabs else 0


if __name__ == "__main__":
    sys.exit(main())
