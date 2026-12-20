"""Compass API: one module per capability area, read and imported by scripts.

Run a script with `compass code -c "<python>"`, `compass code <file.py>` or
a script on standard input. List the modules with `compass code --list`,
print this folder's path with `compass code --where`, then read only the
module a task needs and import it:

    from compassapi import shot
    shot.take("page.html", "out.png")

Modules:

- anim: Ready-to-embed CSS and SMIL animations for review pages, no library.
- meaning: Meaning check: compare each card of a review page with the record lines it cites.
- shot: Page screenshots from one shared headless browser.
"""
