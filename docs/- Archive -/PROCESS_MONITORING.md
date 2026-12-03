# Process monitoring (RAM/CPU) for long runs

This is a simple way to log Bandcamp Player / Qt WebEngine process usage over time (e.g. every minute) so you can leave it running and review later.

---

## Script

Use: `tools/process_monitor.py`

It logs to CSV (default `Logs/process_monitor.csv`).

Requires `psutil`:

```bash
pip install psutil
```

---

## Common usages (Windows)

### Monitor a specific PID

```bash
python "tools/process_monitor.py" --pid 12345 --interval-sec 60 --out "Logs\\monitor_pid_12345.csv"
```

### Auto-pick the largest `QtWebEngineProcess` and log it

```bash
python "tools/process_monitor.py" --pick-largest QtWebEngineProcess --interval-sec 60 --out "Logs\\monitor_qtwebengine.csv"
```

### Run for a fixed duration (e.g. 4 hours)

```bash
python "tools/process_monitor.py" --pick-largest QtWebEngineProcess --interval-sec 60 --duration-min 240 --out "Logs\\monitor_4h.csv"
```

### Sum all `QtWebEngineProcess` memory (matches Task Manager accordion total better)

```bash
python "tools/process_monitor.py" --sum-names QtWebEngineProcess --interval-sec 60 --out "Logs\\monitor_qtwebengine_total.csv"
```

---

## Interpreting the CSV

Columns:
- `timestamp`: local time ISO string
- `pid`, `name`
- `cpu_percent`: process CPU% since the last sample
- `rss_mb`: resident memory in MB (Task Manager “Memory” is roughly this)
- `vms_mb`: virtual memory size in MB
- `num_threads`
- `process_count`: number of processes included (1 for PID mode; N for sum mode)

Tip: `--sum-names QtWebEngineProcess` gives a good “total WebEngine” number on Windows.

