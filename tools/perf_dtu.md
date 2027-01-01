# DTU latency harness

Run from a Windows x64 checkout in PowerShell with Python 3.13. Use a dedicated existing scratch directory. The harness creates and removes a unique child there. It uses a loopback server on an ephemeral port, synthetic registrations, local queues, headless Chromium and short-lived Python PTYs. It needs no live profile or running service.

```powershell
$scratch = (New-Item -ItemType Directory -Force ../Temp/Scratch/my-name).FullName
$env:TEMP = $env:TMP = $scratch
py -3.13 -m venv "$scratch/perf-env"
$python = "$scratch/perf-env/Scripts/python.exe"
& $python -m pip install -r tools/requirements-perf.txt
& $python -m playwright install chromium
& $python tools/perf_dtu.py --scratch $scratch > "$scratch/results.json"
```

The default runs both components sequentially. Use `--component chat` or `--component grid` to separate them. Run `--help` for options. The JSON includes the checked-out commit, machine, parameters, sample counts, nearest-rank percentiles, maxima, proposed p95 budgets and an `over` flag for each measurement. Run with a clean application tree. The commit alone cannot identify local changes.

CI runs only `python tools/test_perf_dtu.py` for this harness. It checks nearest-rank selection and a two-second real server session with eight history messages, two recipients and two sockets, including scratch cleanup. Shared runner timings do not gate merges. The full workload is opt-in.

## Measurement boundaries

- aiChat seeds a dedicated history channel with 500 messages and opens four sockets. Each two-second cycle sends three 128-character messages through one authenticated agent, reads status, then fetches the entire seeded history. Five synthetic peers stay online through the presence tracker. The server raises the scratch router hop limit so the loop guard cannot silence later samples. One warm-up cycle is excluded. The default session lasts 600 seconds.
- HTTP time includes reading the response body and excludes client JSON decoding. Broadcast measures from plain POST start through receiving that message ID on every socket. Mention delivery includes the POST, socket checks and observing matching durable wake files for one or all five recipients. Polling sleeps for 1 ms between attempts. Windows scheduling and file sharing can add delay. No model or agent inference runs.
- Server RSS samples the child process every tenth event-loop probe. Lag measures callback lateness against a 100 ms timer. The samples include timer granularity and probe overhead. The count varies with scheduling. A single run cannot establish a memory leak.
- TermGrid uses one warm-up and 30 samples per path. Layout reads and resolves one workspace with eight shell panes. Spawn measures a real ConPTY shell pane from start through a Python ready marker, excluding teardown.
- Inbox reuses Job #48's Playwright fixture in a fresh page and context per trial. The stages measure from the first GET request event to handler entry, return from fulfill, and request completion. Completion can precede return. These timings characterize the mocked Inbox API and actual workspace script served through Playwright. They do not estimate live API latency or the time until a user can click.
- Bounds are 2–600 seconds, 1–2,000 history messages, 1–20 peers and sockets each, and 1–100 grid samples. A missing response, socket message, expected wake, history row count, layout pane count, PTY marker or route timing fails the run.

## Interpreting the numbers

Proposed budgets reserve 20 ms for a local send, 10 ms for a status read and 50 ms for a history page. The delivery allowances include queue writes and client observation. The 20 ms timer allowance accommodates Windows scheduling. RSS uses a provisional 128 MiB review threshold. The grid targets allow a quarter second to start a shell and 50 ms for a fixture request to finish. These are review proposals for the default workload.

Repeat on the same host with the same versions, parameters and similar background load. Compare p50 and p95 with a provisional tolerance of the larger of 5 ms or 30% of the baseline, and 10% for RSS. If outside tolerance, repeat three times and compare the median of each statistic. Keep outliers visible and investigate before attributing changes to code. The workload and counts are fixed under normal load. Wall times vary, particularly for small samples on a shared desktop.

## Job #66 baseline at 74d75437

Windows 10 build 19045, Intel Family 6 Model 158, eight logical processors, Python 3.13.13, Playwright 1.64.1, psutil 7.2.2. Separate component invocations overlapped on a shared machine. Values are milliseconds except RSS in MiB. Bold p95 values exceed the proposed budget.

| Path | Count | p50 | p95 | Max | Budget |
| --- | ---: | ---: | ---: | ---: | ---: |
| Plain POST | 300 | 5.65 | 8.15 | 43.75 | 20 |
| Mention POST | 300 | 13.19 | 18.42 | 21.56 | 20 |
| @all POST | 300 | 13.51 | 19.07 | 226.17 | 20 |
| Broadcast to four sockets | 300 | 5.86 | 8.42 | 44.02 | 30 |
| Mention through one wake | 300 | 20.16 | 27.95 | 41.47 | 50 |
| @all through five wakes | 300 | 80.86 | **103.42** | 364.00 | 100 |
| GET /api/status | 300 | 2.37 | 3.39 | 5.34 | 10 |
| GET /api/messages, 500 rows | 300 | 25.53 | 35.97 | 74.27 | 50 |
| Event-loop lag | 5482 | 9.02 | 16.08 | 145.11 | 20 |
| Server RSS (MiB) | 548 | 81.77 | 83.43 | 83.88 | 128 |
| Resolve layout | 30 | 7.64 | 13.09 | 15.34 | 20 |
| Spawn to ready | 30 | 109.87 | 166.65 | 1702.57 | 250 |
| web-workspaces.js handler | 30 | 0.52 | 0.74 | 0.77 | 5 |
| web-workspaces.js fulfill return | 30 | 3.38 | 5.93 | 7.38 | 25 |
| web-workspaces.js finished | 30 | 27.76 | 38.52 | 38.68 | 50 |
| Inbox handler | 30 | 0.50 | 0.90 | 0.91 | 5 |
| Inbox fulfill return | 30 | 20.82 | **50.04** | 68.50 | 25 |
| Inbox finished | 30 | 56.20 | **95.72** | 101.56 | 50 |

The ten-minute session completed 300 cycles. RSS went from 80.16 to 83.88 MiB. Five-way delivery missed its target by 3.42 ms while the HTTP response stayed inside budget. A separate 60-second check gave 81.75 ms p95 for delivery and 13.12 ms for the POST. The shorter run does not establish ten-minute repeatability. Check duration and queue history before proposing changes.

The table shows the first TermGrid batch. One spawn took 1.70 seconds despite a passing p95. With 30 observations p95 is the second slowest sample.

Three 30-trial batches on the assigned base gave the following p95 values. Inbox exceeded both budgets in every batch. Its exact timing and the spawn tail varied beyond tolerance, so use the repeated direction of the overrun for triage. These results do not identify the cause of any historical browser timeout.

| Path (ms) | First | Second | Third | Median p95 |
| --- | ---: | ---: | ---: | ---: |
| Spawn | 166.65 | 165.59 | 228.89 | 166.65 |
| Inbox fulfill return | 50.04 | 107.13 | 72.23 | 72.23 |
| Inbox finished | 95.72 | 140.81 | 93.73 | 95.72 |
| web-workspaces.js finished | 38.52 | 48.86 | 39.92 | 39.92 |

The browser assets changed after measurement. A short compatibility check passed on 709462f0. The table remains tied to 74d75437.
