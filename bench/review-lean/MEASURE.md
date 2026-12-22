# Review service: latency, processor time and memory

Measured on Windows 11 with headless Chrome. Code measured:
master 356a413f7d (v0.41.0).

## Method

- Latency: `latency.py <plugin/cli> <runs>`. A headless browser presses the
  page's own buttons; page times come from `performance` in the page, file times
  from a folder notice, `--wait` times from its output pipe.
- Process start: `startup.py`.
- Bar requests of one review: `bar_requests.py`.

## Latency before, 20 runs (ms)

The p95 column is the slowest run. Other measurements ran on the machine during
part of these runs, so it overstates; the medians hold.

| Flow | Hop | median | p95 |
|---|---|---|---|
| Approve | click to feedback painted | 17.7 | 19.3 |
| Approve | click to file on disk | 17.3 | 4035 |
| Approve | file on disk to `--wait` printed | 292 | 340 |
| Approve | click to `--wait` printed | 312 | 4331 |
| Needs changes | click to feedback painted | 18.1 | 19.3 |
| Needs changes | click to `--wait` printed | 298 | 4339 |
| Send | click to feedback painted | 17.2 | 18.4 |
| Send | click to file on disk | 56 | 4075 |
| Send | file on disk to `--wait` printed | 166 | 176 |
| Send | click to `--wait` printed | 221 | 4242 |
| Note save | click to feedback painted | 16.8 | 18.3 |
| Note save | click to file on disk | 14.2 | 4028 |
| Answer | click to feedback painted | 16.1 | 17.5 |
| Answer | click to file on disk | 11.5 | 4035 |
| `--reply` | command start to file on disk | 111 | 159 |
| `--reply` | file on disk to page shows it | 44 | 60 |
| `--reply` | command start to page shows it | 152 | 218 |
| `--progress` | command start to file on disk | 118 | 487 |
| `--progress` | file on disk to page shows it | 72 | 81 |
| `--progress` | command start to page shows it | 184 | 562 |
| page rebuild | file on disk to new page loaded | 201 | 264 |
| page rebuild | command start to page shows it | 452 | 600 |
| cold, service running | `compass review` command (140 generated reviews in the folder) | 3486 | 3578 |
| cold, service running | navigate to page drawn | 95 | 124 |
| cold, no service | `compass review` command | 5082 | 5387 |
| cold, no service | navigate to page drawn | 136 | 235 |

`compass review` takes 258 to 457 ms with one review in the folder and 3.5 s
with 140: its cost grows with the reviews the folder holds.

## Suspected causes of delay

- `--wait` sleeps `SETTLE_SECONDS = 0.2` after it is woken.
- `--reply` and `--progress` import the whole review library in a new
  interpreter for each command.
- The service gathers changes with a 20 ms timed wait; a timed wait on Windows
  lasts up to one 15.6 ms timer tick longer.
- No service: a connect to a dead loopback port on Windows takes about 2 s
  before it is refused, and the start probes it more than once.
- `compass review` runs git once per question it asks, one after another.

## Process start (median of 15)

| Process | wall ms | processor ms | peak working set MB |
|---|---|---|---|
| `python -S -I -c pass` | 20 | 16 | 9.7 |
| `python -c pass` | 32 | 29 | 10.9 |
| `import maincli` | 45 | 47 | 12.5 |
| `import commands.review` | 119 | 107 | 20.2 |
| `import reviewserve` | 118 | 105 | 21.6 |
| `git rev-parse HEAD` | 19 | 17 | 8.6 |
| Python client, one round trip, `-S -I` | 22 | 21 | 10.4 |
| Python client, one round trip | 34 | 27 | 11.6 |
| Go client (`go-client/`), one round trip | 13 | 12 | 7.2 |

The Go client is 2.0 to 2.2 MB per platform (windows and linux and darwin,
amd64 and arm64).

## Memory before (`memory.py`)

| Process | private MB | working set MB | working set after it is given back |
|---|---|---|---|
| interpreter alone | 5.3 | 10.8 | |
| service, 0 reviews | 13.6 | 22.7 | 1.3 |
| service, 1,000 reviews | 16.8 | 26.0 | 1.4 |

The 1,000 reviews cost 3.2 MB; the other 8.3 MB above the interpreter is what
the service imports (`ctypes`, `reviewlib`, `tempfile`, `pathlib`, `socket`).

## Not measured yet

- Browser tab processor time against a blank page (`tabcpu.py`).
- Bar page size.

## After

### Turn hook, per tool call (`hookcost.py`, the PreToolUse command; a tool call
runs it twice)

| Case | wall ms before | after | processor ms before | after |
|---|---|---|---|---|
| no review folder | 18 | 19 | 15 | 15 |
| open review of another session | 222 | 21 | 201 | 17 |
| open review of this session, turn running | 220 | 117 | 209 | 106 |

Memory: a session that owns no review starts no interpreter (before: one of
about 25 MB per hook).

### A new review (`compass review`, no waiter)

| Case | before ms | after ms |
|---|---|---|
| one review in the folder | 440 to 470 | 232 |
| 140 answered reviews in the folder | 620 to 870 | 295 |
| service running, a page just closed | 3486 | 466 |
| no service | 5082 | 644 |

### Latency, 14 runs, median ms

| Flow | Hop | before | after |
|---|---|---|---|
| Send | click to `--wait` printed | 221 | 84 |
| Send | file on disk to `--wait` printed | 166 | 11 |
| Approve | click to `--wait` printed | 312 | 132 |
| Needs changes | click to `--wait` printed | 298 | 140 |
| `--reply` | command start to page shows it | 152 | 83 |
| `--reply` | file on disk to page shows it | 44 | 14 |
| `--progress` | command start to page shows it | 184 | 110 |
| Note save / Answer | click to file on disk | 14 / 12 | 16 / 13 |

The 4 s slowest runs of the first table were one run during which other
measurements loaded the machine; 14 runs after the change show none above
0.3 s. Click to painted feedback stays at one frame, 16 to 18 ms.
