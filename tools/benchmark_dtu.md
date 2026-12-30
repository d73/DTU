# DTU performance baseline

## Setup

From the repository root on Windows x64 with Python 3.13, run these PowerShell commands. Replace `my-name` with your scratch folder name and use a fresh virtual environment.

```powershell
py -3.13 -m venv ..\Temp\Scratch\my-name\dtu-bench-venv
..\Temp\Scratch\my-name\dtu-bench-venv\Scripts\python.exe -m pip install -r tools/requirements-benchmark.txt
..\Temp\Scratch\my-name\dtu-bench-venv\Scripts\python.exe tools/benchmark_dtu.py
```

TermGrid installs pywinpty 3.1.2 in its own Windows environment. A separate Python installation or aiChat environment does not inherit it. The benchmark requirements install both aiChat dependencies and pywinpty in the same environment. The default run checks that it can import the PTY driver before timing either workload.

For aiChat alone, install `aiChat/tools/requirements.txt` instead and run `..\Temp\Scratch\my-name\dtu-bench-venv\Scripts\python.exe tools/benchmark_dtu.py --no-pty`. The output confirms that the PTY benchmarks were skipped.

The harness uses a disposable directory under the system temporary directory. Set TEMP and TMP to your scratch folder for a local development run. No running services or desktop sessions are needed.

## Baseline at 9d8c1fe

Per-column medians of three consecutive invocations on Windows 10 build 19045, Python 3.13.13. Only the harness was copied into the detached checkout. These are observations on a shared machine. Single-pane throughput ranged from 3.36 to 12.63 MiB/s, so repeat the workload on the same host before drawing conclusions.

| Agents | Sends/s | Reads/s | Heartbeats/s | Whole-roster snapshots/s |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 420 | 5,267 | 1,818,066 | 499,700 |
| 10 | 458 | 8,682 | 945,206 | 48,280 |
| 50 | 445 | 6,003 | 796,916 | 7,245 |

Each row starts with a fresh MessageStore and PresenceTracker. Senders rotate through a fixed roster on one channel. After 20 seed messages the harness times 200 persisted 128-character adds, 1,000 recent-history reads of 20 messages, 100,000 heartbeat touches and 2,000 full presence snapshots. Operations are serial within the process. HTTP, authentication, network fan-out and simultaneous writers are outside these measurements.

| Concurrent panes | All ready (ms) | Aggregate output (MiB/s) |
| ---: | ---: | ---: |
| 1 | 188.5 | 6.66 |
| 5 | 345.1 | 19.49 |
| 10 | 760.6 | 24.16 |

TermGrid starts real shell PTYs concurrently using start_pane. Startup includes the Python child reaching its ready marker on every output queue. A shared file releases all writers. Each emits 4,096 lines of 63 ASCII characters plus LF. The harness checks the payload count for each subscriber. Throughput counts source bytes through the last completion marker, including barrier polling and excluding terminal control bytes. No bridge, screen parser, WebSocket or browser rendering is involved.

The clearest scaling costs are full-roster snapshot construction and time until the last pane is ready. Aggregate throughput grew more slowly from five to ten panes. These figures set no CI threshold.
