# Cost of one review service per project

Measured by `python measure.py --design per-project` on Windows 11.

Projects: one with 1,000 waiting reviews, and 20 with 50 waiting and 150 ended reviews each, all written through `reviewlib` (`make_projects.py`).

| Service | Processes | Private MB | Idle processor s per 10 min | List cold ms | List warm ms | Click to drawn ms | Bytes a click loads |
|---|---|---|---|---|---|---|---|
| the project with 1,000 waiting | 1 | 20.6 | 0.001 | 1172 | 1.2 | 214 | 728,026 |
| one project with 50 waiting and 150 ended (median of 20; click and bytes of garden-01) | 1 | 16.4 | 0.001 | 316 | 1.7 | 156 | 728,008 |
| all 21 projects | 21 | 349.2 | 0.024 | 7582 (starts in turn) | 8.5 (asked at once) | | |

8 tabs of one project: 3 drew (median draw 134 ms), 3 got a live update.

- Private MB: private bytes after the idle window, each service having read its reviews and drawn one bar.
- Idle processor: `QueryProcessCycleTime` over 600 s with no page connected, as seconds at 4.11 billion cycles per second, per 10 minutes.
- List cold: from the start of `compass review --serve` to a waiting list that holds every waiting review. The files are in the system's file cache.
- List warm: the median of 30 asks of the bar's waiting list, which answers 20 rows and a count.
- Click to drawn: the median of 5 clicks in a bar's "Waiting on you" list, in a headless browser, to the clicked review's page with its note layer.
- Bytes a click loads: the bar, its scripts and styles, and its page, with an empty cache.
- Tabs: a shown review holds 2 connections (`/live` and its page's event stream) and a browser opens at most 6 to one port, so the tabs past the third wait.

The figures `--check` reads:

```json
{
 "design": "per-project",
 "projects": 21,
 "processes": 21,
 "idle_seconds": 600,
 "cycles_per_second": 4114231652.0,
 "figures": {
  "private_mb": 349.23828125,
  "idle_cpu_s": 0.02410661731985528,
  "list_all_warm_ms": 8.471899993310217
 },
 "rows": [
  {
   "name": "allotment",
   "waiting": 1000,
   "ended": 0,
   "private_mb": 20.62109375,
   "idle_cycles": 4983029,
   "idle_cpu_s": 0.0012111687968706531,
   "list_cold_ms": 1171.5288999985205,
   "list_warm_ms": 1.2307499964663293,
   "click_ms": 213.99060000112513,
   "page_bytes": 728026
  },
  {
   "name": "garden-01",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.5078125,
   "idle_cycles": 4951590,
   "idle_cpu_s": 0.001203527272848855,
   "list_cold_ms": 303.1170000031125,
   "list_warm_ms": 1.657950004300801,
   "click_ms": 155.63860000111163,
   "page_bytes": 728008
  },
  {
   "name": "garden-02",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.38671875,
   "idle_cycles": 4552513,
   "idle_cpu_s": 0.0011065281163220217,
   "list_cold_ms": 332.6452000037534,
   "list_warm_ms": 1.3843999986420386
  },
  {
   "name": "garden-03",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.22265625,
   "idle_cycles": 4566764,
   "idle_cpu_s": 0.0011099919465594544,
   "list_cold_ms": 288.13369999988936,
   "list_warm_ms": 1.713899997412227
  },
  {
   "name": "garden-04",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.31640625,
   "idle_cycles": 4607006,
   "idle_cpu_s": 0.0011197731167520558,
   "list_cold_ms": 291.3254000013694,
   "list_warm_ms": 1.1558000041986816
  },
  {
   "name": "garden-05",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.609375,
   "idle_cycles": 4710969,
   "idle_cpu_s": 0.001145042233513982,
   "list_cold_ms": 347.0396999982768,
   "list_warm_ms": 1.601150001079077
  },
  {
   "name": "garden-06",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.4609375,
   "idle_cycles": 4352136,
   "idle_cpu_s": 0.001057824733297249,
   "list_cold_ms": 270.95180000469554,
   "list_warm_ms": 1.9116999974357896
  },
  {
   "name": "garden-07",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.35546875,
   "idle_cycles": 4889970,
   "idle_cpu_s": 0.0011885499927119807,
   "list_cold_ms": 287.10980000323616,
   "list_warm_ms": 12.22444999802974
  },
  {
   "name": "garden-08",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.6640625,
   "idle_cycles": 5097474,
   "idle_cpu_s": 0.0012389856554435939,
   "list_cold_ms": 301.08990000007907,
   "list_warm_ms": 1.3908499968238175
  },
  {
   "name": "garden-09",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.73828125,
   "idle_cycles": 4224278,
   "idle_cpu_s": 0.0010267477277188571,
   "list_cold_ms": 318.36219999968307,
   "list_warm_ms": 1.6946499999903608
  },
  {
   "name": "garden-10",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.1875,
   "idle_cycles": 4652699,
   "idle_cpu_s": 0.0011308792001875347,
   "list_cold_ms": 342.03689999412745,
   "list_warm_ms": 2.010899999731919
  },
  {
   "name": "garden-11",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.375,
   "idle_cycles": 4310214,
   "idle_cpu_s": 0.0010476352244056868,
   "list_cold_ms": 313.7112000040361,
   "list_warm_ms": 1.4748000030522235
  },
  {
   "name": "garden-12",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.21484375,
   "idle_cycles": 5014473,
   "idle_cpu_s": 0.0012188115361861983,
   "list_cold_ms": 315.49939999968046,
   "list_warm_ms": 1.5698999995947815
  },
  {
   "name": "garden-13",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.39453125,
   "idle_cycles": 4325305,
   "idle_cpu_s": 0.0010513032239925998,
   "list_cold_ms": 316.77460000355495,
   "list_warm_ms": 1.3163500007067341
  },
  {
   "name": "garden-14",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.23046875,
   "idle_cycles": 4473699,
   "idle_cpu_s": 0.0010873716840482856,
   "list_cold_ms": 374.45120000484167,
   "list_warm_ms": 1.3078000010864343
  },
  {
   "name": "garden-15",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.58984375,
   "idle_cycles": 5657105,
   "idle_cpu_s": 0.0013750088664185893,
   "list_cold_ms": 409.3319000021438,
   "list_warm_ms": 13.22720000098343
  },
  {
   "name": "garden-16",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.46484375,
   "idle_cycles": 4467834,
   "idle_cpu_s": 0.0010859461444831643,
   "list_cold_ms": 320.19629999558674,
   "list_warm_ms": 7.120149995898828
  },
  {
   "name": "garden-17",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.2578125,
   "idle_cycles": 4212960,
   "idle_cpu_s": 0.00102399678879336,
   "list_cold_ms": 341.5647000001627,
   "list_warm_ms": 1.802899998438079
  },
  {
   "name": "garden-18",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.3671875,
   "idle_cycles": 5096634,
   "idle_cpu_s": 0.0012387814860941135,
   "list_cold_ms": 331.62959999754094,
   "list_warm_ms": 1.572200002556201
  },
  {
   "name": "garden-19",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.6328125,
   "idle_cycles": 5073579,
   "idle_cpu_s": 0.0012331777666271281,
   "list_cold_ms": 305.49949999840464,
   "list_warm_ms": 1.7515500003355555
  },
  {
   "name": "garden-20",
   "waiting": 50,
   "ended": 150,
   "private_mb": 16.640625,
   "idle_cycles": 4959977,
   "idle_cpu_s": 0.001205565806579916,
   "list_cold_ms": 300.14659999869764,
   "list_warm_ms": 1.9211499966331758
  }
 ],
 "tabs": {
  "tabs": 8,
  "drawn": 3,
  "updated": 3,
  "draw_ms": 133.85479999851668
 }
}
```
