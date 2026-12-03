#!/usr/bin/env python3
"""
Simple GUI wrapper for tools/process_monitor.py.

- Start/stop monitoring
- Live table view (tail of CSV)
- Session notes saved alongside CSV

GUI toolkit: Tkinter (stdlib).

Logs: see Logs/process_monitor_gui.log (and process_monitor_worker.log for the child process).
Admin is not required; psutil works for normal users unless security software blocks it.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

_TOOLS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TOOLS_DIR.parent
_DEFAULT_LOGS = _REPO_ROOT / "Logs"

# Must match tools/process_monitor.py header row.
_SETTINGS_PATH = _TOOLS_DIR / "process_monitor_gui_settings.json"
_SETTINGS_VERSION = 1

_CSV_DEFAULT_HEADER = [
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


def _default_settings() -> dict:
    return {
        "version": _SETTINGS_VERSION,
        "geometry": "820x520",
        "mode": "sum",
        "names": "QtWebEngineProcess",
        "pid": "",
        "interval_sec": 60,
        "duration_min": 0,
        "out_csv": str(_DEFAULT_LOGS / "monitor_qtwebengine_total.csv"),
        "omit_empty": True,
        "start_fresh": True,
        "warn_csv_in_use": False,
        "auto_follow": True,
        "visible_columns": ["timestamp", "cpu", "rss", "count"],
        "column_widths": {
            "timestamp": 170,
            "cpu": 80,
            "rss": 90,
            "vms": 90,
            "count": 70,
        },
        "paned_sash_ratio": 2 / 3,
    }


def _load_settings() -> dict:
    base = _default_settings()
    try:
        if _SETTINGS_PATH.is_file():
            with open(_SETTINGS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                base.update(data)
    except Exception as e:
        logging.getLogger("process_monitor_gui").debug("load settings: %s", e)
    # Normalize visible columns to known ids
    vc = base.get("visible_columns")
    if isinstance(vc, list):
        allowed = {"timestamp", "cpu", "rss", "vms", "count"}
        base["visible_columns"] = [c for c in vc if c in allowed] or list(_default_settings()["visible_columns"])
    cw = base.get("column_widths")
    merged_w = dict(_default_settings()["column_widths"])
    if isinstance(cw, dict):
        for k, v in cw.items():
            if k in merged_w:
                try:
                    merged_w[k] = max(20, int(v))
                except (TypeError, ValueError):
                    pass
    base["column_widths"] = merged_w
    return base


def _setup_logging() -> logging.Logger:
    """File logging for the GUI process (debug + crash diagnosis)."""
    try:
        _DEFAULT_LOGS.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    log_path = _DEFAULT_LOGS / "process_monitor_gui.log"
    lg = logging.getLogger("process_monitor_gui")
    lg.setLevel(logging.DEBUG)
    lg.handlers.clear()
    try:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        lg.addHandler(fh)
    except Exception as e:
        print(f"Could not open {log_path}: {e}", file=sys.stderr)
    lg.info("GUI starting (python=%s cwd=%s)", sys.executable, os.getcwd())
    return lg


_LOG = logging.getLogger("process_monitor_gui")


def _normalize_output_path(raw: str) -> str:
    """Strip newlines (bad paste), collapse path for --out."""
    t = (raw or "").strip().replace("\r", "").replace("\n", "")
    if not t:
        return ""
    return os.path.normpath(os.path.expanduser(t))


def _read_tail_csv_rows(path: str, max_rows: int = 200) -> list[dict]:
    """Read only the tail of a large CSV (avoids freezing on multi-MB files)."""
    max_bytes = 512 * 1024
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            sz = f.tell()
            start = max(0, sz - max_bytes)
            f.seek(start)
            raw = f.read().decode("utf-8", errors="replace")
    except OSError as e:
        _LOG.debug("tail read failed: %s", e)
        return []
    lines = raw.splitlines()
    if not lines:
        return []
    if start > 0:
        lines = lines[1:]
    buf = io.StringIO("\n".join(lines))
    try:
        reader = csv.DictReader(buf)
        rows = list(reader)
    except Exception as e:
        _LOG.debug("csv parse tail failed: %s", e)
        return []
    return rows[-max_rows:]


@dataclass
class MonitorConfig:
    mode: str  # "sum" | "pick_largest" | "pid"
    names: str
    pid: str
    interval_sec: int
    duration_min: int
    out_csv: str
    omit_empty: bool


class MonitorGUI(tk.Tk):
    def __init__(self):
        self._settings = _load_settings()
        self._save_settings_after_id: str | None = None
        super().__init__()
        self.title("Bandcamp Player - Process Monitor")
        self.minsize(760, 460)
        geom = self._settings.get("geometry", "820x520")
        if isinstance(geom, str) and geom.strip():
            self.geometry(geom.strip())
        else:
            self.geometry("820x520")

        self._proc: subprocess.Popen | None = None
        self._tail_thread: threading.Thread | None = None
        self._tail_stop = threading.Event()
        self._run_started_at: float = 0.0
        self._run_duration_min: int = 0
        self._run_clock_after: int | None = None
        self._worker_stderr_f: io.TextIOBase | None = None
        self._psutil_import_logged = False
        self._active_mode: str | None = None
        self._active_pid: str = ""
        self._all_table_columns = ("timestamp", "cpu", "rss", "vms", "count")
        self._table_column_labels = {
            "timestamp": "Timestamp",
            "cpu": "CPU % (total)",
            "rss": "RSS MB",
            "vms": "VMS MB",
            "count": "# Procs",
        }
        self._visible_table_columns = list(self._settings.get("visible_columns", _default_settings()["visible_columns"]))

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()

    def _build_ui(self):
        s = self._settings
        root = ttk.Frame(self, padding=8)
        root.pack(fill="both", expand=True)

        top = ttk.LabelFrame(root, text="Monitor settings", padding=6)
        top.pack(fill="x")

        self.mode_var = tk.StringVar(value=str(s.get("mode", "sum")))
        modes = ttk.Frame(top)
        modes.pack(fill="x")
        ttk.Radiobutton(modes, text="Sum names", value="sum", variable=self.mode_var, command=self._sync_mode).pack(side="left")
        ttk.Radiobutton(modes, text="Pick largest", value="pick_largest", variable=self.mode_var, command=self._sync_mode).pack(side="left", padx=(12, 0))
        ttk.Radiobutton(modes, text="PID", value="pid", variable=self.mode_var, command=self._sync_mode).pack(side="left", padx=(12, 0))

        row1 = ttk.Frame(top)
        row1.pack(fill="x", pady=(4, 0))
        ttk.Label(row1, text="Process names:").pack(side="left")
        self.names_entry = ttk.Entry(row1)
        self.names_entry.insert(0, str(s.get("names", "QtWebEngineProcess")))
        self.names_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))

        ttk.Label(row1, text="PID:").pack(side="left", padx=(12, 0))
        self.pid_entry = ttk.Entry(row1, width=10)
        self.pid_entry.insert(0, str(s.get("pid", "")))
        self.pid_entry.pack(side="left", padx=(8, 0))

        hint = ttk.Label(
            top,
            text=(
                "Tip: Task Manager titles (e.g. QtWebEngine internal process) differ from the "
                "exe name (QtWebEngineProcess.exe). Either works here; space = multiple names."
            ),
            wraplength=720,
        )
        hint.pack(fill="x", pady=(4, 0), anchor="w")

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Label(row2, text="Interval (sec):").pack(side="left")
        try:
            _iv = int(s.get("interval_sec", 60))
        except (TypeError, ValueError):
            _iv = 60
        self.interval_var = tk.IntVar(value=max(1, _iv))
        ttk.Spinbox(row2, from_=1, to=3600, textvariable=self.interval_var, width=8).pack(side="left", padx=(8, 0))

        ttk.Label(row2, text="Duration (min, 0=until stop):").pack(side="left", padx=(12, 0))
        try:
            _dv = int(s.get("duration_min", 0))
        except (TypeError, ValueError):
            _dv = 0
        self.duration_var = tk.IntVar(value=max(0, _dv))
        ttk.Spinbox(row2, from_=0, to=999999, textvariable=self.duration_var, width=10).pack(side="left", padx=(8, 0))

        row2b = ttk.Frame(top)
        row2b.pack(fill="x", pady=(4, 0))
        self.omit_empty_var = tk.BooleanVar(value=bool(s.get("omit_empty", True)))
        ttk.Checkbutton(
            row2b,
            text="Skip CSV rows when no processes match (sum mode)",
            variable=self.omit_empty_var,
        ).pack(anchor="w")
        self.start_fresh_var = tk.BooleanVar(value=bool(s.get("start_fresh", True)))
        ttk.Checkbutton(
            row2b,
            text="Start fresh each run (clear existing CSV rows on Start)",
            variable=self.start_fresh_var,
        ).pack(anchor="w")

        self.warn_if_csv_in_use_var = tk.BooleanVar(value=bool(s.get("warn_csv_in_use", False)))
        ttk.Checkbutton(
            row2b,
            text="Prompt if another process_monitor is already using this CSV (off = just log)",
            variable=self.warn_if_csv_in_use_var,
        ).pack(anchor="w")

        row3 = ttk.Frame(top)
        row3.pack(fill="x", pady=(4, 0))
        ttk.Label(row3, text="Output CSV:").pack(side="left")
        self.out_entry = ttk.Entry(row3)
        default_out = str(s.get("out_csv", str(_DEFAULT_LOGS / "monitor_qtwebengine_total.csv")))
        self.out_entry.insert(0, default_out)
        self.out_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        ttk.Button(row3, text="Browse…", command=self._browse_out).pack(side="left", padx=(8, 0))

        btns = ttk.Frame(top)
        btns.pack(fill="x", pady=(6, 0))
        self.start_btn = ttk.Button(btns, text="Start", command=self._start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(btns, text="Stop", command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="Clear log…", command=self._clear_log).pack(side="left", padx=(8, 0))
        self.status_var = tk.StringVar(value="Idle")
        ttk.Label(btns, textvariable=self.status_var).pack(side="left", padx=(12, 0))

        mid = ttk.PanedWindow(root, orient="horizontal")
        mid.pack(fill="both", expand=True, pady=(8, 0))
        self._mid_pane = mid

        table_frame = ttk.LabelFrame(mid, text="Live CSV tail", padding=4)
        notes_frame = ttk.LabelFrame(mid, text="Session notes", padding=4)
        mid.add(table_frame, weight=2)
        mid.add(notes_frame, weight=1)

        table_wrap = ttk.Frame(table_frame)
        table_wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(
            table_wrap,
            columns=self._all_table_columns,
            show="headings",
            height=12,
            selectmode="extended",
        )
        self.tree.heading("timestamp", text=self._table_column_labels["timestamp"])
        self.tree.heading("cpu", text=self._table_column_labels["cpu"])
        self.tree.heading("rss", text=self._table_column_labels["rss"])
        self.tree.heading("vms", text=self._table_column_labels["vms"])
        self.tree.heading("count", text=self._table_column_labels["count"])
        _cw_def = _default_settings()["column_widths"]
        cw = self._settings.get("column_widths") or {}
        _anchors = {"timestamp": "w", "cpu": "e", "rss": "e", "vms": "e", "count": "e"}
        for col in self._all_table_columns:
            w = cw.get(col, _cw_def.get(col, 80))
            try:
                wn = max(20, int(w))
            except (TypeError, ValueError):
                try:
                    wn = max(20, int(_cw_def.get(col, 80)))
                except (TypeError, ValueError):
                    wn = 80
            self.tree.column(col, width=wn, anchor=_anchors.get(col, "e"))
        self.tree.configure(displaycolumns=tuple(self._visible_table_columns))
        self.tree_scroll = ttk.Scrollbar(table_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=self.tree_scroll.set)
        trow = ttk.Frame(table_wrap)
        trow.pack(fill="x", pady=(0, 4))
        ttk.Button(trow, text="Delete selected rows…", command=self._delete_selected_rows).pack(side="left")
        ttk.Button(trow, text="Clear log…", command=self._clear_log).pack(side="left", padx=(8, 0))
        ttk.Button(trow, text="Columns…", command=self._open_columns_picker).pack(side="left", padx=(8, 0))
        self.auto_follow_var = tk.BooleanVar(value=bool(s.get("auto_follow", True)))
        ttk.Checkbutton(trow, text="Auto-follow latest", variable=self.auto_follow_var).pack(side="right")
        self.tree_scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Delete>", lambda _e: self._delete_selected_rows())
        self.tree.bind("<ButtonRelease-1>", self._on_tree_release_save_settings)
        self._mid_pane.bind("<ButtonRelease-1>", lambda _e: self._schedule_save_settings())

        self.notes = tk.Text(notes_frame, height=6, wrap="word")
        self.notes.pack(fill="both", expand=True)
        ttk.Button(notes_frame, text="Save notes", command=self._save_notes).pack(anchor="e", pady=(4, 0))

        self.bind("<Configure>", self._on_root_configure)

        def _trace_schedule(*_a: object) -> None:
            self._schedule_save_settings()

        try:
            self.mode_var.trace_add("write", _trace_schedule)
            self.interval_var.trace_add("write", _trace_schedule)
            self.duration_var.trace_add("write", _trace_schedule)
            self.omit_empty_var.trace_add("write", _trace_schedule)
            self.start_fresh_var.trace_add("write", _trace_schedule)
            self.warn_if_csv_in_use_var.trace_add("write", _trace_schedule)
            self.auto_follow_var.trace_add("write", _trace_schedule)
        except Exception:
            pass
        for ent in (self.names_entry, self.pid_entry, self.out_entry):
            ent.bind("<KeyRelease>", lambda _e: self._schedule_save_settings())

        self._sync_mode()
        self.after(150, self._set_initial_sash)

    def _on_root_configure(self, event: object) -> None:
        try:
            if getattr(event, "widget", None) is not self:
                return
        except Exception:
            return
        self._schedule_save_settings()

    def _on_close(self):
        """Stop worker and tail thread so the process exits cleanly (console can close)."""
        self._cancel_run_clock()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception as e:
                _LOG.debug("terminate on close: %s", e)
            try:
                self._proc.wait(timeout=8)
            except Exception:
                pass
            self._proc = None
        self._tail_stop.set()
        self._join_tail_thread()
        self._close_worker_stderr()
        if self._save_settings_after_id is not None:
            try:
                self.after_cancel(self._save_settings_after_id)
            except Exception:
                pass
            self._save_settings_after_id = None
        try:
            self._save_settings()
        except Exception:
            pass
        self.destroy()

    def _paned_sash_ratio(self) -> float:
        try:
            mid = getattr(self, "_mid_pane", None)
            if mid is None:
                return float(self._settings.get("paned_sash_ratio", 2 / 3))
            w = mid.winfo_width()
            if w <= 40:
                return float(self._settings.get("paned_sash_ratio", 2 / 3))
            pos = mid.sashpos(0)
            return max(0.1, min(0.9, float(pos) / float(w)))
        except Exception:
            return float(self._settings.get("paned_sash_ratio", 2 / 3))

    def _save_settings(self) -> None:
        try:
            data = {
                "version": _SETTINGS_VERSION,
                "geometry": self.geometry(),
                "mode": self.mode_var.get(),
                "names": self.names_entry.get(),
                "pid": self.pid_entry.get().strip(),
                "interval_sec": int(self.interval_var.get() or 60),
                "duration_min": int(self.duration_var.get() or 0),
                "out_csv": self.out_entry.get().strip() or str(_DEFAULT_LOGS / "process_monitor.csv"),
                "omit_empty": bool(self.omit_empty_var.get()),
                "start_fresh": bool(self.start_fresh_var.get()),
                "warn_csv_in_use": bool(self.warn_if_csv_in_use_var.get()),
                "auto_follow": bool(self.auto_follow_var.get()),
                "visible_columns": list(self._visible_table_columns),
                "column_widths": {c: int(self.tree.column(c, "width")) for c in self._all_table_columns},
                "paned_sash_ratio": self._paned_sash_ratio(),
            }
            _SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(_SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            self._settings.update(data)
        except Exception as e:
            _LOG.debug("save settings: %s", e)

    def _schedule_save_settings(self) -> None:
        if self._save_settings_after_id is not None:
            try:
                self.after_cancel(self._save_settings_after_id)
            except Exception:
                pass
        self._save_settings_after_id = self.after(400, self._save_settings_debounced)

    def _save_settings_debounced(self) -> None:
        self._save_settings_after_id = None
        self._save_settings()

    def _on_tree_release_save_settings(self, event: object) -> None:
        try:
            if self.tree.identify_region(event.x, event.y) == "separator":  # type: ignore[attr-defined]
                self._schedule_save_settings()
        except Exception:
            pass

    def _browse_out(self):
        fn = filedialog.asksaveasfilename(
            title="Select output CSV",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile=os.path.basename(self.out_entry.get() or "monitor.csv"),
        )
        if fn:
            self.out_entry.delete(0, "end")
            self.out_entry.insert(0, fn)
            self._schedule_save_settings()

    def _set_initial_sash(self):
        try:
            mid = getattr(self, "_mid_pane", None)
            if mid is None:
                return
            self.update_idletasks()
            w = mid.winfo_width()
            if w > 40:
                ratio = float(self._settings.get("paned_sash_ratio", 2 / 3))
                ratio = max(0.1, min(0.9, ratio))
                mid.sashpos(0, int(w * ratio))
        except Exception:
            pass

    def _sync_mode(self):
        mode = self.mode_var.get()
        if mode == "pid":
            self.pid_entry.configure(state="normal")
        else:
            self.pid_entry.configure(state="disabled")

    def _config(self) -> MonitorConfig:
        out = _normalize_output_path(self.out_entry.get())
        return MonitorConfig(
            mode=self.mode_var.get(),
            names=self.names_entry.get().strip(),
            pid=self.pid_entry.get().strip(),
            interval_sec=int(self.interval_var.get() or 60),
            duration_min=int(self.duration_var.get() or 0),
            out_csv=out or str(_DEFAULT_LOGS / "process_monitor.csv"),
            omit_empty=bool(self.omit_empty_var.get()),
        )

    def _worker_log_path(self) -> str:
        return str(_DEFAULT_LOGS / "process_monitor_worker.log")

    def _worker_stderr_path(self) -> str:
        return str(_DEFAULT_LOGS / "process_monitor_worker_stderr.log")

    def _close_worker_stderr(self) -> None:
        if self._worker_stderr_f is not None:
            try:
                self._worker_stderr_f.flush()
                self._worker_stderr_f.close()
            except Exception:
                pass
            self._worker_stderr_f = None

    def _join_tail_thread(self, timeout: float = 2.5) -> None:
        """Ensure the previous tail thread exited (avoids duplicate pollers after Stop→Start)."""
        if self._tail_thread is None:
            return
        t = self._tail_thread
        try:
            t.join(timeout=timeout)
        except Exception:
            pass
        if t.is_alive():
            _LOG.warning("tail thread did not exit within %ss", timeout)
        self._tail_thread = None

    def _monitor_cmd(self, cfg: MonitorConfig) -> list[str]:
        script = str(_TOOLS_DIR / "process_monitor.py")
        cmd = [sys.executable, script]
        names = [n for n in (cfg.names.split() if cfg.names else []) if n]
        if cfg.mode == "pid":
            if not cfg.pid:
                raise ValueError("PID mode requires a PID.")
            cmd += ["--pid", str(int(cfg.pid))]
        elif cfg.mode == "pick_largest":
            if not names:
                raise ValueError("Pick largest requires at least one process name.")
            cmd += ["--pick-largest", *names]
        else:
            if not names:
                raise ValueError("Sum mode requires at least one process name.")
            cmd += ["--sum-names", *names]
        cmd += ["--interval-sec", str(cfg.interval_sec), "--out", cfg.out_csv]
        cmd += ["--log-file", self._worker_log_path()]
        if cfg.duration_min:
            cmd += ["--duration-min", str(cfg.duration_min)]
        if cfg.omit_empty:
            cmd += ["--omit-empty"]
        return cmd

    def _popen_kwargs(self) -> dict:
        """Do not use PIPE (blocks GUI thread on readline). Hide console on Windows."""
        kw: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            try:
                kw["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
            except Exception:
                pass
        return kw

    def _other_monitors_on_csv(self, out_csv: str) -> list[tuple[int, str]]:
        """Return (pid, exe) for other processes running process_monitor.py with the same --out."""
        try:
            import psutil
        except Exception as e:
            if not self._psutil_import_logged:
                self._psutil_import_logged = True
                _LOG.debug("duplicate CSV check skipped (psutil not available): %s", e)
            return []
        target = os.path.normcase(os.path.abspath(out_csv))
        found: list[tuple[int, str]] = []
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                if p.pid == os.getpid():
                    continue
                if not p.is_running():
                    continue
                cl = p.info.get("cmdline") or []
                if not any("process_monitor.py" in str(x) for x in cl):
                    continue
                if "--out" not in cl:
                    continue
                i = cl.index("--out")
                if i + 1 >= len(cl):
                    continue
                other = os.path.normcase(os.path.abspath(cl[i + 1]))
                if other != target:
                    continue
                exe = (p.info.get("name") or "") or str(cl[0] if cl else "")
                found.append((int(p.pid), exe))
            except Exception:
                continue
        return found

    def _handle_other_monitors_on_csv(self, out_csv: str) -> bool:
        """Log duplicate writers; optionally prompt. Returns True to cancel start."""
        others = self._other_monitors_on_csv(out_csv)
        if not others:
            return False
        pids = ", ".join(str(pid) for pid, _ in others)
        _LOG.warning(
            "Other process_monitor.py instance(s) on same CSV (--out=%s): PIDs %s",
            out_csv,
            pids,
        )
        if not self.warn_if_csv_in_use_var.get():
            return False
        ok = messagebox.askokcancel(
            "Another monitor may be using this CSV",
            "Another process_monitor.py is already writing to this file (PID(s): "
            f"{pids}).\n\n"
            "That usually means a leftover worker from an earlier run, or a second copy "
            "you started from the command line. Two writers on one file can mix rows.\n\n"
            "Stop the other process in Task Manager if needed, or use a different CSV.\n\n"
            "Start anyway?",
        )
        return not ok

    def _tick_run_clock(self):
        if self._proc is None:
            self._run_clock_after = None
            return
        elapsed = max(0.0, time.time() - self._run_started_at)
        em = int(elapsed // 60)
        es = int(elapsed % 60)
        if self._run_duration_min > 0:
            total = self._run_duration_min * 60.0
            rem = max(0.0, total - elapsed)
            rm = int(rem // 60)
            rs = int(rem % 60)
            self.status_var.set(
                f"Running… {em}:{es:02d} elapsed · {rm}:{rs:02d} left (cap {self._run_duration_min} min)"
            )
        else:
            self.status_var.set(f"Running… {em}:{es:02d} elapsed · no time limit")
        self._run_clock_after = self.after(1000, self._tick_run_clock)

    def _cancel_run_clock(self):
        if self._run_clock_after is not None:
            try:
                self.after_cancel(self._run_clock_after)
            except Exception:
                pass
            self._run_clock_after = None

    def _start(self):
        if self._proc is not None:
            return
        cfg = self._config()
        try:
            cmd = self._monitor_cmd(cfg)
        except Exception as e:
            _LOG.exception("invalid config")
            messagebox.showerror("Invalid config", str(e))
            return

        if self._handle_other_monitors_on_csv(cfg.out_csv):
            return

        if bool(self.start_fresh_var.get()) and self._csv_has_data_rows(cfg.out_csv):
            try:
                # Start fresh with known-good columns to avoid legacy header mismatches.
                self._truncate_csv_header_only(cfg.out_csv, preserve_existing_header=False)
            except OSError as e:
                _LOG.exception("could not reset CSV before start")
                messagebox.showerror("Could not reset CSV", str(e))
                return
        self._clear_tree_only()

        _LOG.info("start cmd=%s", " ".join(cmd))
        Path(os.path.dirname(os.path.abspath(cfg.out_csv))).mkdir(parents=True, exist_ok=True)
        try:
            _DEFAULT_LOGS.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        self._tail_stop.set()
        self._join_tail_thread()
        self._tail_stop.clear()
        self._close_worker_stderr()
        try:
            self._worker_stderr_f = open(self._worker_stderr_path(), "a", encoding="utf-8")
            self._worker_stderr_f.write(f"\n--- worker session {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
            self._worker_stderr_f.flush()
        except OSError as e:
            _LOG.warning("stderr log open failed: %s", e)
            self._worker_stderr_f = None
        try:
            kw = self._popen_kwargs()
            if self._worker_stderr_f is not None:
                kw["stderr"] = self._worker_stderr_f
            self._proc = subprocess.Popen(cmd, **kw)
        except Exception as e:
            self._close_worker_stderr()
            _LOG.exception("Popen failed")
            messagebox.showerror("Could not start monitor", str(e))
            return

        self._run_started_at = time.time()
        self._run_duration_min = int(cfg.duration_min or 0)
        self._active_mode = cfg.mode
        self._active_pid = cfg.pid.strip()
        self._cancel_run_clock()
        self._tick_run_clock()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._start_tail_thread(cfg.out_csv)
        self.after(300, self._poll_child_exit)

    def _poll_child_exit(self):
        """Non-blocking: subprocess stdout is DEVNULL so we never block the Tk thread."""
        if self._proc is None:
            return
        code = self._proc.poll()
        if code is not None:
            _LOG.info("worker exited code=%s", code)
            self._stop(from_child=True)
            if code not in (0, None):
                log_path = self._worker_log_path()
                err_path = self._worker_stderr_path()
                self.status_var.set(f"Stopped (code {code}) - see Logs folder")
                try:
                    messagebox.showwarning(
                        "Monitor stopped",
                        f"Worker exited with code {code}.\n\n"
                        f"Log:\n{log_path}\n\n"
                        f"Errors (tracebacks, stderr):\n{err_path}",
                    )
                except Exception:
                    pass
            return
        self.after(500, self._poll_child_exit)

    def _stop(self, from_child: bool = False):
        if self._proc is None and not from_child:
            return
        self._cancel_run_clock()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception as e:
                _LOG.debug("terminate: %s", e)
            try:
                self._proc.wait(timeout=8)
            except Exception:
                pass
            self._proc = None
        self._close_worker_stderr()
        self._tail_stop.set()
        self._join_tail_thread()
        self._active_mode = None
        self._active_pid = ""
        self.status_var.set("Idle")
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")

    def _start_tail_thread(self, csv_path: str):
        def run():
            last_mtime = 0.0
            while not self._tail_stop.is_set():
                try:
                    if os.path.exists(csv_path):
                        m = os.path.getmtime(csv_path)
                        if m != last_mtime:
                            last_mtime = m
                            rows = _read_tail_csv_rows(csv_path, max_rows=200)
                            self.after(0, lambda r=rows: self._render_rows(r))
                except Exception as e:
                    _LOG.debug("tail thread: %s", e)
                time.sleep(0.8)

        self._tail_thread = threading.Thread(target=run, daemon=True)
        self._tail_thread.start()

    def _clear_tree_only(self) -> None:
        try:
            if not self.winfo_exists():
                return
            for item in self.tree.get_children():
                self.tree.delete(item)
        except Exception as e:
            _LOG.debug("clear_tree_only: %s", e)

    def _apply_display_columns(self, cols: list[str]) -> None:
        # Keep a stable order and always show at least one column.
        filtered = [c for c in self._all_table_columns if c in cols]
        if not filtered:
            filtered = ["timestamp"]
        self._visible_table_columns = filtered
        try:
            self.tree.configure(displaycolumns=tuple(self._visible_table_columns))
        except Exception as e:
            _LOG.debug("apply display columns: %s", e)
        self._schedule_save_settings()

    def _open_columns_picker(self) -> None:
        dlg = tk.Toplevel(self)
        dlg.title("Visible columns")
        dlg.transient(self)
        dlg.resizable(False, False)
        dlg.grab_set()

        body = ttk.Frame(dlg, padding=8)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Select columns to show in the table:").pack(anchor="w", pady=(0, 6))

        vars_map: dict[str, tk.BooleanVar] = {}
        for c in self._all_table_columns:
            v = tk.BooleanVar(value=(c in self._visible_table_columns))
            vars_map[c] = v
            ttk.Checkbutton(body, text=self._table_column_labels.get(c, c), variable=v).pack(anchor="w")

        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(8, 0))

        def apply_and_close() -> None:
            selected = [c for c in self._all_table_columns if vars_map[c].get()]
            self._apply_display_columns(selected)
            dlg.destroy()

        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right")
        ttk.Button(btns, text="Apply", command=apply_and_close).pack(side="right", padx=(0, 8))

    def _truncate_csv_header_only(self, csv_path: str, preserve_existing_header: bool = True) -> None:
        fieldnames: list[str] | None = None
        if preserve_existing_header:
            try:
                with open(csv_path, newline="", encoding="utf-8") as f:
                    reader = csv.reader(f)
                    row = next(reader, None)
                    if row and any(c.strip() for c in row):
                        fieldnames = list(row)
            except OSError:
                pass
        if not fieldnames:
            fieldnames = list(_CSV_DEFAULT_HEADER)
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(fieldnames)

    def _csv_has_data_rows(self, csv_path: str) -> bool:
        try:
            with open(csv_path, newline="", encoding="utf-8") as f:
                reader = csv.reader(f)
                _ = next(reader, None)  # header
                for row in reader:
                    if any(str(c).strip() for c in row):
                        return True
        except OSError:
            return False
        return False

    def _clear_log(self) -> None:
        if self._proc is not None:
            if not messagebox.askyesno(
                "Monitor running",
                "Stop the monitor before clearing the log file.\n\n"
                "Stop the monitor now?",
            ):
                return
            self._stop()

        csv_path = self.out_entry.get().strip() or str(_DEFAULT_LOGS / "process_monitor.csv")
        if not os.path.isfile(csv_path):
            self._clear_tree_only()
            messagebox.showinfo("Clear log", "No CSV file at this path yet. The table is empty.")
            return

        if not messagebox.askyesno(
            "Clear log",
            "Remove all data rows from the CSV file?\n\n"
            f"{csv_path}\n\n"
            "Column headers are kept.\n\n"
            "Choose No to clear only the on-screen table (CSV unchanged).",
        ):
            self._clear_tree_only()
            messagebox.showinfo("Clear log", "Table cleared. The CSV file was not changed.")
            return

        try:
            self._truncate_csv_header_only(csv_path)
        except OSError as e:
            _LOG.exception("truncate csv")
            messagebox.showerror("Could not clear CSV", str(e))
            return

        _LOG.info("cleared CSV to header: %s", csv_path)
        rows_tail = _read_tail_csv_rows(csv_path, max_rows=200)
        self._render_rows(rows_tail)
        messagebox.showinfo("Clear log", "All data rows were removed from the CSV.")

    def _render_rows(self, rows):
        try:
            if not self.winfo_exists():
                return
            filtered = rows
            if self._proc is not None and self._active_mode == "pid" and self._active_pid:
                pid_text = self._active_pid
                filtered = [r for r in rows if str(r.get("pid", "")).strip() == pid_text]
            self._clear_tree_only()
            displayed = filtered[-50:]
            for r in displayed:
                cpu_display = r.get("cpu_percent_total", "")
                if cpu_display in ("", None):
                    cpu_display = r.get("cpu_percent", "")
                rss_display = (
                    r.get("rss_mb")
                    or r.get("working_set_mb")
                    or r.get("memory_mb")
                    or r.get("rss")
                    or ""
                )
                self.tree.insert(
                    "",
                    "end",
                    values=(
                        r.get("timestamp", ""),
                        cpu_display,
                        rss_display,
                        (
                            r.get("vms_mb")
                            or r.get("virtual_mb")
                            or r.get("vms")
                            or ""
                        ),
                        r.get("process_count", ""),
                    ),
                )
            if displayed and bool(self.auto_follow_var.get()):
                self.tree.yview_moveto(1.0)
        except Exception as e:
            _LOG.debug("render_rows: %s", e)

    def _notes_path(self) -> str:
        csv_path = self.out_entry.get().strip() or str(_DEFAULT_LOGS / "process_monitor.csv")
        base = os.path.splitext(csv_path)[0]
        return base + "_notes.txt"

    def _save_notes(self):
        p = self._notes_path()
        try:
            Path(os.path.dirname(os.path.abspath(p))).mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.notes.get("1.0", "end").rstrip() + "\n")
            messagebox.showinfo("Saved", f"Notes saved to:\n{p}")
        except Exception as e:
            _LOG.exception("save notes")
            messagebox.showerror("Failed to save notes", str(e))

    def _delete_selected_rows(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("No selection", "Select one or more rows in the table first.")
            return

        if self._proc is not None:
            if not messagebox.askyesno(
                "Monitor running",
                "Stop the monitor before editing the CSV so the file is not appended while rewriting.",
            ):
                return
            self._stop()

        csv_path = self.out_entry.get().strip() or str(_DEFAULT_LOGS / "process_monitor.csv")
        if not os.path.isfile(csv_path):
            messagebox.showerror("Missing file", f"CSV not found:\n{csv_path}")
            return

        def _cell(v) -> str:
            if v is None:
                return ""
            return str(v).strip()

        keys_to_remove: set[tuple[str, str, str, str]] = set()
        for iid in sel:
            vals = self.tree.item(iid, "values")
            if len(vals) < 4:
                continue
            keys_to_remove.add((_cell(vals[0]), _cell(vals[1]), _cell(vals[2]), _cell(vals[3])))

        if not keys_to_remove:
            return

        try:
            with open(csv_path, newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                fieldnames = reader.fieldnames
                if not fieldnames:
                    messagebox.showerror("CSV error", "CSV has no header row.")
                    return
                rows = list(reader)
        except OSError as e:
            _LOG.exception("read csv for delete")
            messagebox.showerror("CSV read failed", str(e))
            return

        def row_key(r: dict) -> tuple[str, str, str, str]:
            return (
                _cell(r.get("timestamp")),
                _cell(r.get("cpu_percent")),
                _cell(r.get("rss_mb")),
                _cell(r.get("process_count")),
            )

        def keep_row(r: dict) -> bool:
            return row_key(r) not in keys_to_remove

        kept = [r for r in rows if keep_row(r)]
        n_del = len(rows) - len(kept)
        if n_del <= 0:
            messagebox.showinfo(
                "No rows removed",
                "No CSV rows matched the selection (table may be stale - try again after refresh).",
            )
            return

        if not messagebox.askyesno("Delete rows", f"Remove {n_del} row(s) from:\n{csv_path}?"):
            return

        try:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                for r in kept:
                    w.writerow(r)
        except OSError as e:
            _LOG.exception("write csv after delete")
            messagebox.showerror("CSV write failed", str(e))
            return

        _LOG.info("deleted %s rows from %s", n_del, csv_path)
        rows_tail = _read_tail_csv_rows(csv_path, max_rows=200)
        self._render_rows(rows_tail)
        messagebox.showinfo("Deleted", f"Removed {n_del} row(s).")


def _time_iso() -> str:
    import datetime as _dt

    return _dt.datetime.now().isoformat(timespec="seconds")


def main():
    _setup_logging()
    try:
        app = MonitorGUI()
        app.mainloop()
    except Exception:
        tb = traceback.format_exc()
        _LOG.critical("GUI crash:\n%s", tb)
        try:
            crash = _DEFAULT_LOGS / "process_monitor_gui_crash.log"
            crash.parent.mkdir(parents=True, exist_ok=True)
            with open(crash, "a", encoding="utf-8") as f:
                f.write(f"\n--- {_time_iso()} ---\n")
                f.write(tb)
        except Exception:
            pass
        raise


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        print(traceback.format_exc(), file=sys.stderr)
        raise SystemExit(1)
