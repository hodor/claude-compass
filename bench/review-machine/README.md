# Cost bench of the review service

What the review service costs on a machine with many projects, and whether a
change keeps it inside its budgets.

| Script | What it does |
|---|---|
| `make_projects.py` | builds 21 scratch projects with real review history |
| `measure.py` | starts the services and measures them; a `per-project` run writes `BASELINE.md` |
| `tabs.py` | opens N headless tabs of one project; each must draw and update |

```
python bench/review-machine/measure.py --design per-project
python bench/review-machine/measure.py --design machine [--home] [--check]
python bench/review-machine/tabs.py --tabs 50 [--check]
```

A full run takes over 10 minutes, most of it the idle window
(`--idle-seconds`; a shorter window leaves `BASELINE.md` as it is). Run one
heavy job at a time. A project that a service of an earlier run still serves is
refused, with the process id to stop.

## Where it runs

- Everything is under `D:\compass\review-machine` (elsewhere than Windows,
  `scratch/` in this folder): projects, the scratch `COMPASS_HOME`, the home
  folder, the browser profile and temporary files.
- Project services take ports from 41000, the tabs project 41100, the main
  port of the machine service 41900. Ports 8760 to 8969 are refused.
- Window launches are off, and the browser is headless.
- The process counters are read through the Windows API.

## Projects

The projects are built once and kept; `--rebuild` builds them again, which a
change of what `reviewlib` writes calls for.

## Budgets (`--check`)

| Figure | Budget |
|---|---|
| Private memory of the service | the 1,000-review service of `BASELINE.md`, plus 0.5 MB per further project |
| Processor time while idle | 0.1 s per 10 minutes |
| List of the page for every project, warm | 50 ms |
| That page's bytes | 150 KB |
| That page's draw | 1 s |
| Processor time of its tab while idle | 0.1 s per 10 minutes |
| `tabs.py` | every tab draws and gets a live update |

## What `--design machine` reads from the service

- `compass review --serve` in a project returns once the project is attached,
  and `<vault>/tmp/review/serve.json` names the port, secret and process.
- `COMPASS_HOME/review-service.json` holds the service's `pid`.
- `compass review --all` prints the page's address, `/home/<token>`, or hands
  it to the browser. The page's rows link to `/go/` addresses.
- `--home` times the list as a GET of the page's address and counts the bytes
  the browser loaded to draw it.
