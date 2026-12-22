# Review service: latency, processor time and memory

Measured on Windows 11 with headless Chrome. Code measured:
master 356a413f7d (v0.41.0).

## Method

- Latency: `latency.py <plugin/cli> <runs>`. A headless browser presses the
  page's own buttons; page times come from `performance` in the page, file times
  from a folder notice, `--wait` times from its output pipe.
- Process start: `startup.py`.
- Bar requests of one review: `bar_requests.py`.

## Latency before, one run (a 20-run median and p95 table follows)

| Flow | Hop | ms |
|---|---|---|
| Send / Note save / Answer | click to feedback painted | 17 / 16 / 15 |
| Send / Note save / Answer | click to file on disk | 38 / 8 / 6 |
| Send | file on disk to `--wait` printed | 177 |
| Send | click to `--wait` printed | 214 |
| `--reply` | command start to file on disk | 91 |
| `--reply` | file on disk to page shows it | 36 |
| `--progress` | file on disk to page shows it | 73 |
| page rebuild | file on disk to new page loaded | 179 |
| cold, service running | `compass review` command | 258 to 457 |
| cold, service running | navigate to page drawn | 114 to 158 |
| cold, no service | `compass review` command | 5032 |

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

## Not measured yet

- Browser tab processor time against a blank page.
- Bar page size and service memory at 1,000 reviews.
