"""Compass API: one module per capability area, read and imported by scripts.

Run a script with `compass code -c "<python>"`, `compass code <file.py>` or
a script on standard input. List the modules with `compass code --list`,
print this folder's path with `compass code --where`, then read only the
module a task needs and import it:

    from compassapi import shot
    shot.take("page.html", "out.png")

Modules:

- anim: Ready-to-embed CSS and SMIL animations for review pages, no library.
- coldread: Blind reader: judge each card of a review page from the human's own words and the card alone.
- fountain: Fountain check: compare a script edit with its earlier bytes and report the breaks that plain text shows.
- meaning: Meaning check: compare each card of a review page with the record lines it cites.
- parts: Compass parts: label each piece of context text as Compass text, work inside Compass's agents, or everything else.
- privacy: Privacy guard: find private information in text, a staged diff, or commits about to be pushed.
- readings: Saved readings: save a token reading on this machine, list the saved ones, load one, compare two, and read an old period again.
- render: Render tools: run a build command with stdin closed and a time limit, and install Manim and LaTeX under the Compass system folder.
- shot: Page screenshots from one shared headless browser.
- tokens: Token reading: every request of a project's Claude Code sessions, counted once, with exact tokens and list-price cost.
- trials: Trials: keep a trial of a project's own tasks and compare its runs.
- usagepage: Reading pages: draw a token reading, or a comparison of two, as a Markdown record and a page with bars.
"""
