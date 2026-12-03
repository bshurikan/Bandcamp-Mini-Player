#!/usr/bin/env python3
"""
Lightweight process monitor for Bandcamp Player / QtWebEngine.

Logs per-minute CPU% and RSS (MB) to CSV so you can leave the app running and review later.

On Windows, Task Manager shows friendly titles (e.g. "QtWebEngine internal process"); psutil
reports the executable name (e.g. QtWebEngineProcess.exe). This tool matches both via aliases
and normalized exe names — you can also type QtWebEngineProcess or QtWebEngine.

Requires: psutil (pip install psutil).
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import logging
import os
import sys
import time
import traceback

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None


# Task Manager shows friendly titles; psutil uses the executable image name (e.g. QtWebEngineProcess.exe).
_DISPLAY_NAME_TO_EXE_KEY: dict[str, str] = {
    "qtwebengine internal process": "qtwebengineprocess",
    "qt webengine internal process": "qtwebengineprocess",
}

_CSV_HEADER_NEW = [
    "timestamp",
    "pid",
    "name",
    "cpu_percent",
    "cpu_percent_raw",
    "cpu_percent_total",
    "rss_mb",
    "vms_mb",
    "num_threads",
    "process_count",
]

_CSV_HEADER_OLD = [
    "timestamp",
    "pid",
    "name",
    "cpu_percent",
    "rss_mb",
    "vms_mb",
    "num_threads",
    "process_count",
]


def _normalize_exe_name(name: str) -> str:
    s = (name or "").strip().lower()
    if s.endswith(".exe"):
        s = s[:-4]
    return s


def _query_match_keys(q: str) -> list[str]:
    """Expand one user string to normalized exe keys to test against process.name()."""
    q = (q or "").strip()
    if not q:
        return []
    qn = " ".join(q.lower().split())
    if qn in _DISPLAY_NAME_TO_EXE_KEY:
        return [_DISPLAY_NAME_TO_EXE_KEY[qn]]
    return [_normalize_exe_name(q)]


def _exe_name_matches_query(proc_name: str, query: str) -> bool:
    """True if psutil's process name matches a user-supplied pattern (exe or Task Manager-style)."""
    key = _normalize_exe_name(proc_name)
    if not key:
        return False
    for t in _query_match_keys(query):
        if not t:
            continue
        if key == t:
            return True
        # Abbreviated input, e.g. "QtWebEngine" or "QtWebEngineProcess"
        if len(t) >= 8 and key.startswith(t):
            return True
    return False


def _proc_matches_any_name(proc_name: str, names: list[str]) -> bool:
    for n in names:
        if n and _exe_name_matches_query(proc_name, n):
            return True
    return False


def _now_iso() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def _fmt_mb(n_bytes: int | float | None) -> float | None:
    if n_bytes is None:
        return None
    try:
        return round(float(n_bytes) / (1024 * 1024), 1)
    except Exception:
        return None


def _to_total_cpu_percent(raw_cpu: float | None, logical_cpus: int) -> float | None:
    """Convert psutil per-core CPU% to Task Manager-like total CPU%."""
    if raw_cpu is None:
        return None
    try:
        return round(float(raw_cpu) / max(1, int(logical_cpus)), 1)
    except Exception:
        return None


def _sleep_respecting_duration(start: float, max_seconds: int, interval: int) -> bool:
    """
    Sleep up to `interval` seconds, but do not sleep past `max_seconds` wall time from `start`.
    Returns False if the duration cap is already reached (caller should stop the loop).
    """
    if max_seconds <= 0:
        time.sleep(interval)
        return True
    remaining = max_seconds - (time.time() - start)
    if remaining <= 0:
        return False
    time.sleep(min(float(interval), float(remaining)))
    return True


def _pick_largest_by_name(names: list[str]) -> int | None:
    best_pid = None
    best_rss = -1
    names = [n for n in names if n and str(n).strip()]
    if not names:
        return None
    for p in psutil.process_iter(attrs=["pid", "name", "memory_info"]):
        try:
            nm = p.info.get("name") or ""
            if not _proc_matches_any_name(nm, names):
                continue
            mi = p.info.get("memory_info")
            rss = int(getattr(mi, "rss", 0) or 0)
            if rss > best_rss:
                best_rss = rss
                best_pid = int(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception:
            continue
    return best_pid


def _iter_processes_by_name(names: list[str]):
    names = [n for n in names if n and str(n).strip()]
    if not names:
        return
    for p in psutil.process_iter(attrs=["pid", "name"]):
        try:
            nm = p.info.get("name") or ""
            if _proc_matches_any_name(nm, names):
                yield p
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception:
            continue


def _normalize_out_csv_path(raw: str) -> str:
    """Strip accidental newlines from GUI paste; normalize for the OS."""
    s = (raw or "").strip().replace("\r", "").replace("\n", "")
    if not s:
        s = os.path.join("Logs", "process_monitor.csv")
    return os.path.normpath(os.path.expanduser(s))


def _is_nonempty_file(path: str) -> bool:
    try:
        return os.path.isfile(path) and os.path.getsize(path) > 0
    except OSError:
        return False


def _write_header_if_needed(path: str) -> None:
    if _is_nonempty_file(path):
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(_CSV_HEADER_NEW)


def _force_write_header(path: str, header: list[str]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)


def _is_supported_header(fieldnames: list[str]) -> bool:
    cols = [str(c).strip() for c in fieldnames]
    if len(cols) != len(set(cols)):
        return False
    return cols == _CSV_HEADER_NEW or cols == _CSV_HEADER_OLD


def _read_csv_fieldnames(path: str) -> list[str]:
    """
    Return the existing CSV header, or create a new file with default header.
    This keeps writes compatible with older CSVs by mapping values by column name.
    """
    if not _is_nonempty_file(path):
        _write_header_if_needed(path)
        return list(_CSV_HEADER_NEW)
    try:
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            row = next(reader, None)
            if row and any(str(c).strip() for c in row):
                cols = [str(c).strip() for c in row]
                if _is_supported_header(cols):
                    return cols
    except Exception:
        pass
    # Unsupported/corrupt header: reset to known-good schema so columns cannot shift.
    _force_write_header(path, list(_CSV_HEADER_NEW))
    return list(_CSV_HEADER_NEW)


def main() -> int:
    if psutil is None:
        print("psutil is required. Install it with: pip install psutil", file=sys.stderr)
        return 2

    ap = argparse.ArgumentParser(description="Log process CPU/RSS to CSV periodically.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--pid", type=int, help="PID to monitor")
    g.add_argument(
        "--pick-largest",
        nargs="+",
        metavar="PROCNAME",
        help="Pick the largest RSS process matching these names (e.g. QtWebEngineProcess python.exe).",
    )
    g.add_argument(
        "--sum-names",
        nargs="+",
        metavar="PROCNAME",
        help="Sum CPU/RSS across all processes matching these names (e.g. QtWebEngineProcess).",
    )
    ap.add_argument("--interval-sec", type=int, default=60, help="Sampling interval in seconds (default 60)")
    ap.add_argument(
        "--out",
        default=os.path.join("Logs", "process_monitor.csv"),
        help="Output CSV path (default Logs/process_monitor.csv)",
    )
    ap.add_argument("--duration-min", type=int, default=0, help="Stop after N minutes (0 = run until Ctrl+C)")
    ap.add_argument(
        "--omit-empty",
        action="store_true",
        help="In sum mode, do not write a row when no processes match (avoids all-zero rows).",
    )
    ap.add_argument(
        "--log-file",
        default="",
        help="Append human-readable log lines here (optional; used by GUI launcher).",
    )
    args = ap.parse_args()

    log_path = str(args.log_file or "").strip()
    if log_path:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        except Exception:
            pass
        try:
            fh = logging.FileHandler(log_path, encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            root = logging.getLogger("process_monitor")
            root.setLevel(logging.DEBUG)
            root.handlers.clear()
            root.addHandler(fh)
            root.info("process_monitor started (log_file=%s)", log_path)
        except Exception as e:
            print(f"Could not open log file {log_path}: {e}", file=sys.stderr)

    _log = logging.getLogger("process_monitor")

    monitor_mode = "pid" if args.pid else ("sum" if args.sum_names else "pick_largest")
    pid = int(args.pid) if args.pid else None
    sum_names = list(args.sum_names or [])
    pick_names = list(args.pick_largest or [])

    interval = max(1, int(args.interval_sec))
    logical_cpus = max(1, int(psutil.cpu_count(logical=True) or 1))
    out_path = _normalize_out_csv_path(str(args.out))
    if os.path.isdir(out_path):
        print(
            f"--out must be a CSV file path, not a directory:\n{out_path}",
            file=sys.stderr,
        )
        return 3
    try:
        _write_header_if_needed(out_path)
        csv_fieldnames = _read_csv_fieldnames(out_path)
    except OSError as e:
        print(f"Could not open or create output CSV {out_path!r}: {e}", file=sys.stderr)
        return 3
    except Exception as e:
        print(f"Could not prepare output CSV {out_path!r}: {e}", file=sys.stderr)
        traceback.print_exc()
        return 3

    start = time.time()
    max_seconds = int(args.duration_min) * 60 if int(args.duration_min) > 0 else 0

    proc = None
    if pid is not None:
        try:
            proc = psutil.Process(pid)
        except Exception as e:
            print(f"Could not open PID {pid}: {e}", file=sys.stderr)
            return 4
        # Prime CPU% (psutil requires an initial call).
        try:
            proc.cpu_percent(interval=None)
        except Exception:
            pass
        print(f"Monitoring pid={pid} name={proc.name()} interval={interval}s -> {out_path}")
    elif sum_names:
        # Sum mode
        print(f"Monitoring sum for names={sum_names} interval={interval}s -> {out_path}")
        # Prime CPU% for currently matching processes so first delta isn't huge/meaningless.
        try:
            for p in _iter_processes_by_name(sum_names):
                try:
                    p.cpu_percent(interval=None)
                except Exception:
                    pass
        except Exception:
            pass
    else:
        print(f"Monitoring pick-largest for names={pick_names} interval={interval}s -> {out_path}")

    try:
        while True:
            if max_seconds and (time.time() - start) >= max_seconds:
                break
            ts = _now_iso()
            write_row = True
            # In pick-largest mode, lazily attach when a matching process appears.
            if proc is None and monitor_mode == "pick_largest":
                picked = _pick_largest_by_name(pick_names)
                if picked is not None:
                    try:
                        proc = psutil.Process(int(picked))
                        pid = int(picked)
                        try:
                            proc.cpu_percent(interval=None)  # prime CPU delta
                        except Exception:
                            pass
                        _log.info("attached to pid=%s name=%s", pid, proc.name())
                    except Exception:
                        proc = None

            if proc is not None:
                try:
                    name = proc.name()
                    cpu_raw = proc.cpu_percent(interval=None)
                    mi = proc.memory_info()
                    rss_mb = _fmt_mb(getattr(mi, "rss", None))
                    vms_mb = _fmt_mb(getattr(mi, "vms", None))
                    threads = proc.num_threads()
                    proc_count = 1
                except (psutil.NoSuchProcess, psutil.ZombieProcess):
                    if monitor_mode == "pick_largest":
                        _log.info("pick-largest target exited; waiting for next matching process")
                        proc = None
                        pid = -1
                        name = "pick:" + ",".join(pick_names)
                        cpu_raw, rss_mb, vms_mb, threads, proc_count = None, None, None, None, 0
                    else:
                        print("Process exited; stopping.")
                        _log.info("target process exited; stopping")
                        break
                except psutil.AccessDenied:
                    name, cpu_raw, rss_mb, vms_mb, threads, proc_count = proc.name(), None, None, None, None, 1
                except Exception:
                    name, cpu_raw, rss_mb, vms_mb, threads, proc_count = proc.name(), None, None, None, None, 1
            elif sum_names:
                # Sum matching processes (best-effort; process list can change between calls).
                cpu_sum = 0.0
                rss_sum = 0
                vms_sum = 0
                thread_sum = 0
                proc_count = 0
                for p in _iter_processes_by_name(sum_names):
                    try:
                        proc_count += 1
                        try:
                            cpu_sum += float(p.cpu_percent(interval=None))
                        except Exception:
                            pass
                        try:
                            mi = p.memory_info()
                            rss_sum += int(getattr(mi, "rss", 0) or 0)
                            vms_sum += int(getattr(mi, "vms", 0) or 0)
                        except Exception:
                            pass
                        try:
                            thread_sum += int(p.num_threads())
                        except Exception:
                            pass
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                    except Exception:
                        continue
                name = "sum:" + ",".join(sum_names)
                cpu_raw = round(cpu_sum, 1) if proc_count else None
                rss_mb = _fmt_mb(rss_sum) if proc_count else None
                vms_mb = _fmt_mb(vms_sum) if proc_count else None
                threads = int(thread_sum) if proc_count else None
                pid = -1
            else:
                # pick-largest mode while no current matching process exists yet (no heartbeat CSV row)
                write_row = False
                name = "pick:" + ",".join(pick_names)
                cpu_raw, rss_mb, vms_mb, threads, proc_count = None, None, None, None, 0
                pid = -1

            if not write_row:
                if not _sleep_respecting_duration(start, max_seconds, interval):
                    break
                continue
            if args.omit_empty and sum_names and proc_count == 0:
                if not _sleep_respecting_duration(start, max_seconds, interval):
                    break
                continue

            cpu_total = _to_total_cpu_percent(cpu_raw, logical_cpus)
            cpu = cpu_total

            row = {
                "timestamp": ts,
                "pid": pid,
                "name": name,
                "cpu_percent": cpu,
                "cpu_percent_raw": cpu_raw,
                "cpu_percent_total": cpu_total,
                "rss_mb": rss_mb,
                "vms_mb": vms_mb,
                "num_threads": threads,
                "process_count": proc_count,
            }
            with open(out_path, "a", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=csv_fieldnames, extrasaction="ignore")
                w.writerow(row)

            if not _sleep_respecting_duration(start, max_seconds, interval):
                break
    except KeyboardInterrupt:
        if _log.handlers:
            _log.info("KeyboardInterrupt")
        pass
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        if log_path:
            try:
                with open(log_path, "a", encoding="utf-8") as lf:
                    lf.write("\n--- CRASH ---\n")
                    lf.write(tb)
            except Exception:
                pass
        return 1

    print("Done.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        try:
            log_path = os.path.join("Logs", "process_monitor_crash.log")
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"\n--- top-level crash {_dt.datetime.now().isoformat()} ---\n")
                lf.write(tb)
        except Exception:
            pass
        raise SystemExit(1)

