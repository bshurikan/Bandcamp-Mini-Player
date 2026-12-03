#!/usr/bin/env python3
"""Build Update Diff GUI - compare two app build folders and package an update.

Pick the PREVIOUS shipped build folder and the NEW build folder. The tool compares every file by
relative path + SHA-256 content hash and reports:

    ADDED    - present in NEW but not in OLD
    CHANGED  - present in both but the contents differ
    REMOVED  - present in OLD but not in NEW (informational; an extract-over update can't delete)

The "update set" is ADDED + CHANGED. Export it as a .zip (paths kept relative to the build root, so
the updater can extract it straight over the install folder) or copy it into an output folder with the
same structure.

User-data / runtime files (settings.json, Logs/, results.sqlite, webengine_storage/, *.log, caches)
are skipped by default so an update never clobbers a user's data. Toggle that off if you really want
a raw folder diff.

Stdlib only (tkinter); run with:  python tools/build_update_diff_gui.py
"""
from __future__ import annotations

import hashlib
import os
import queue
import threading
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

# Files/dirs that are user data or per-machine runtime state - never ship these in an update.
DEFAULT_SKIP_DIR_NAMES = {
    "logs",
    "webengine_storage",
    "__pycache__",
    "blob_storage",
    "gpucache",
    "code cache",
}
DEFAULT_SKIP_FILE_NAMES = {
    "settings.json",
    "results.sqlite",
    "results.sqlite-wal",
    "results.sqlite-shm",
    "results.sqlite-journal",
    "crash_log.txt",
    "error_log.txt",
    "faulthandler.log",
    "update_helper_log.txt",
    "helper.log",
    # Never delta-ship the running updater (self-overwrite lock). Full installer/portable only.
    "update_helper.exe",
    "update helper.exe",
}
DEFAULT_SKIP_SUFFIXES = {".log", ".pyc", ".pyo"}

CHUNK = 1024 * 1024


def _should_skip(rel_parts: Tuple[str, ...], name: str) -> bool:
    lowered_parts = {p.casefold() for p in rel_parts}
    if lowered_parts & DEFAULT_SKIP_DIR_NAMES:
        return True
    n = name.casefold()
    if n in DEFAULT_SKIP_FILE_NAMES:
        return True
    if any(n.endswith(suf) for suf in DEFAULT_SKIP_SUFFIXES):
        return True
    return False


def _index_folder(root: Path, skip_user_data: bool) -> Dict[str, Path]:
    """Map casefolded-relative-path -> absolute path for every file under root."""
    out: Dict[str, Path] = {}
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        rel_dir = d.relative_to(root)
        rel_parts = tuple(part for part in rel_dir.parts if part != ".")
        if skip_user_data and {p.casefold() for p in rel_parts} & DEFAULT_SKIP_DIR_NAMES:
            dirnames[:] = []  # prune walk
            continue
        for fn in filenames:
            if skip_user_data and _should_skip(rel_parts, fn):
                continue
            rel = (rel_dir / fn) if rel_parts else Path(fn)
            rel_str = str(rel).replace("\\", "/")
            out[rel_str.casefold()] = d / fn
    return out


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class DiffWorker(threading.Thread):
    def __init__(self, old: Path, new: Path, skip_user_data: bool, out_q: "queue.Queue"):
        super().__init__(daemon=True)
        self.old = old
        self.new = new
        self.skip_user_data = skip_user_data
        self.q = out_q
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def _emit(self, kind: str, **kw):
        self.q.put({"kind": kind, **kw})

    def run(self):
        try:
            self._emit("status", text="Indexing folders...")
            old_idx = _index_folder(self.old, self.skip_user_data)
            new_idx = _index_folder(self.new, self.skip_user_data)
            if self._stop.is_set():
                return

            old_keys = set(old_idx)
            new_keys = set(new_idx)
            added_keys = sorted(new_keys - old_keys)
            removed_keys = sorted(old_keys - new_keys)
            common_keys = sorted(new_keys & old_keys)

            results: List[dict] = []
            for k in added_keys:
                p = new_idx[k]
                results.append({"status": "ADDED", "rel": k, "size": _safe_size(p)})

            # Compare common files: size first (cheap), then hash only when sizes match.
            total = len(common_keys)
            done = 0
            self._emit("status", text=f"Comparing {total} common files...")
            for k in common_keys:
                if self._stop.is_set():
                    return
                op = old_idx[k]
                np_ = new_idx[k]
                os_size = _safe_size(op)
                ns_size = _safe_size(np_)
                changed = False
                if os_size != ns_size:
                    changed = True
                else:
                    try:
                        changed = _hash_file(op) != _hash_file(np_)
                    except Exception:
                        changed = True  # unreadable -> treat as changed to be safe
                if changed:
                    results.append({"status": "CHANGED", "rel": k, "size": ns_size})
                done += 1
                if done % 25 == 0 or done == total:
                    self._emit("progress", done=done, total=total)

            for k in removed_keys:
                p = old_idx[k]
                results.append({"status": "REMOVED", "rel": k, "size": _safe_size(p)})

            # Stash the absolute NEW paths so export can copy them.
            new_paths = {k: str(new_idx[k]) for k in (set(added_keys) | set(common_keys))}
            self._emit(
                "done",
                results=results,
                new_paths=new_paths,
                counts={
                    "ADDED": len(added_keys),
                    "CHANGED": sum(1 for r in results if r["status"] == "CHANGED"),
                    "REMOVED": len(removed_keys),
                    "common": total,
                },
            )
        except Exception as exc:  # noqa: BLE001
            self._emit("error", text=str(exc))


def _safe_size(p: Path) -> int:
    try:
        return p.stat().st_size
    except Exception:
        return 0


def _human(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{n} B"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Build Update Diff - Bandcamp Mini Player")
        self.geometry("980x680")
        self.minsize(820, 560)

        self.worker: Optional[DiffWorker] = None
        self.q: "queue.Queue" = queue.Queue()
        self.update_set: List[dict] = []  # ADDED + CHANGED rows
        self.new_paths: Dict[str, str] = {}
        self.new_root: Optional[Path] = None

        self._build_ui()
        self.after(80, self._poll_queue)

    # ----- UI -----
    def _build_ui(self):
        pad = {"padx": 8, "pady": 4}
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)

        self.old_var = tk.StringVar()
        self.new_var = tk.StringVar()
        self.out_var = tk.StringVar()
        self.skip_var = tk.BooleanVar(value=True)

        self._folder_row(top, "Previous build folder (OLD):", self.old_var, 0)
        self._folder_row(top, "New build folder (NEW):", self.new_var, 1)
        self._folder_row(top, "Output folder (for zip / copy):", self.out_var, 2)

        opts = ttk.Frame(self)
        opts.pack(fill="x", **pad)
        ttk.Checkbutton(
            opts,
            text="Skip user data / runtime files (settings, Logs, results.sqlite, webengine_storage, *.log)",
            variable=self.skip_var,
        ).pack(side="left")

        btns = ttk.Frame(self)
        btns.pack(fill="x", **pad)
        self.compare_btn = ttk.Button(btns, text="Compare", command=self._on_compare)
        self.compare_btn.pack(side="left")
        self.zip_btn = ttk.Button(btns, text="Export update .zip", command=self._on_export_zip, state="disabled")
        self.zip_btn.pack(side="left", padx=6)
        self.copy_btn = ttk.Button(btns, text="Copy update files to folder", command=self._on_export_folder, state="disabled")
        self.copy_btn.pack(side="left")
        self.filter_var = tk.StringVar(value="all")
        ttk.Label(btns, text="Show:").pack(side="left", padx=(16, 2))
        for label, val in (("All", "all"), ("Added", "ADDED"), ("Changed", "CHANGED"), ("Removed", "REMOVED")):
            ttk.Radiobutton(btns, text=label, value=val, variable=self.filter_var, command=self._refresh_tree).pack(side="left")

        # Results tree
        mid = ttk.Frame(self)
        mid.pack(fill="both", expand=True, **pad)
        cols = ("status", "rel", "size")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings")
        self.tree.heading("status", text="Status")
        self.tree.heading("rel", text="Path (relative to build root)")
        self.tree.heading("size", text="Size")
        self.tree.column("status", width=90, anchor="w", stretch=False)
        self.tree.column("rel", width=720, anchor="w")
        self.tree.column("size", width=90, anchor="e", stretch=False)
        self.tree.tag_configure("ADDED", foreground="#1a7f37")
        self.tree.tag_configure("CHANGED", foreground="#9a6700")
        self.tree.tag_configure("REMOVED", foreground="#b42318")
        vsb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        # Status bar
        bar = ttk.Frame(self)
        bar.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar(value="Pick the OLD and NEW build folders, then Compare.")
        ttk.Label(bar, textvariable=self.status_var, anchor="w").pack(side="left", fill="x", expand=True, padx=8)
        self.progress = ttk.Progressbar(bar, mode="determinate", length=220)
        self.progress.pack(side="right", padx=8, pady=4)

        self._all_rows: List[dict] = []

    def _folder_row(self, parent, label, var, row):
        ttk.Label(parent, text=label, width=30, anchor="w").grid(row=row, column=0, sticky="w", pady=3)
        ent = ttk.Entry(parent, textvariable=var)
        ent.grid(row=row, column=1, sticky="ew", padx=6)
        ttk.Button(parent, text="Browse...", command=lambda v=var: self._browse(v)).grid(row=row, column=2)
        parent.columnconfigure(1, weight=1)

    def _browse(self, var: tk.StringVar):
        d = filedialog.askdirectory(title="Select folder", initialdir=var.get() or os.getcwd())
        if d:
            var.set(d)

    # ----- actions -----
    def _on_compare(self):
        old = Path(self.old_var.get().strip()) if self.old_var.get().strip() else None
        new = Path(self.new_var.get().strip()) if self.new_var.get().strip() else None
        if not old or not old.is_dir():
            messagebox.showerror("Missing folder", "Please choose a valid OLD build folder.")
            return
        if not new or not new.is_dir():
            messagebox.showerror("Missing folder", "Please choose a valid NEW build folder.")
            return
        if old.resolve() == new.resolve():
            messagebox.showerror("Same folder", "OLD and NEW folders are the same.")
            return
        self.new_root = new.resolve()
        self.tree.delete(*self.tree.get_children())
        self._all_rows = []
        self.update_set = []
        self.new_paths = {}
        self.zip_btn.config(state="disabled")
        self.copy_btn.config(state="disabled")
        self.compare_btn.config(state="disabled")
        self.progress.config(value=0, maximum=100)
        self.status_var.set("Comparing...")
        self.worker = DiffWorker(old, new, self.skip_var.get(), self.q)
        self.worker.start()

    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                self._handle(msg)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    def _handle(self, msg: dict):
        kind = msg.get("kind")
        if kind == "status":
            self.status_var.set(msg["text"])
        elif kind == "progress":
            total = max(1, msg["total"])
            self.progress.config(maximum=total, value=msg["done"])
            self.status_var.set(f"Hashing common files... {msg['done']}/{total}")
        elif kind == "error":
            self.compare_btn.config(state="normal")
            messagebox.showerror("Compare failed", msg["text"])
            self.status_var.set("Compare failed.")
        elif kind == "done":
            self._all_rows = msg["results"]
            self.new_paths = msg["new_paths"]
            self.update_set = [r for r in self._all_rows if r["status"] in ("ADDED", "CHANGED")]
            c = msg["counts"]
            self.compare_btn.config(state="normal")
            has_update = bool(self.update_set)
            self.zip_btn.config(state="normal" if has_update else "disabled")
            self.copy_btn.config(state="normal" if has_update else "disabled")
            self.progress.config(value=self.progress["maximum"])
            total_size = sum(r["size"] for r in self.update_set)
            self.status_var.set(
                f"Done. {c['ADDED']} added, {c['CHANGED']} changed, {c['REMOVED']} removed "
                f"(removed files are NOT shipped). Update set: {len(self.update_set)} files, "
                f"{_human(total_size)}."
            )
            self._refresh_tree()

    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        flt = self.filter_var.get()
        # Order: ADDED, CHANGED, REMOVED for readability.
        order = {"ADDED": 0, "CHANGED": 1, "REMOVED": 2}
        rows = sorted(self._all_rows, key=lambda r: (order.get(r["status"], 9), r["rel"]))
        for r in rows:
            if flt != "all" and r["status"] != flt:
                continue
            self.tree.insert(
                "", "end",
                values=(r["status"], r["rel"], _human(r["size"])),
                tags=(r["status"],),
            )

    def _resolve_output_dir(self) -> Optional[Path]:
        out = self.out_var.get().strip()
        if not out:
            messagebox.showerror("No output folder", "Choose an Output folder first.")
            return None
        p = Path(out)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Output folder", f"Could not create output folder:\n{exc}")
            return None
        return p

    def _on_export_zip(self):
        if not self.update_set:
            return
        out_dir = self._resolve_output_dir()
        if not out_dir:
            return
        ts = time.strftime("%Y%m%d_%H%M%S")
        zip_path = out_dir / f"update_{ts}.zip"
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for r in self.update_set:
                    rel = r["rel"]
                    src = self.new_paths.get(rel)
                    if not src:
                        continue
                    # Preserve original-cased relative path from the NEW build for the arcname.
                    arc = self._original_rel(src)
                    zf.write(src, arcname=arc)
            messagebox.showinfo(
                "Update zip created",
                f"Wrote {len(self.update_set)} files to:\n{zip_path}\n\n"
                "Extract this over the install folder (the updater does this automatically).",
            )
            self.status_var.set(f"Created {zip_path}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Zip failed", str(exc))

    def _on_export_folder(self):
        if not self.update_set:
            return
        out_dir = self._resolve_output_dir()
        if not out_dir:
            return
        import shutil

        copied = 0
        try:
            for r in self.update_set:
                rel = r["rel"]
                src = self.new_paths.get(rel)
                if not src:
                    continue
                arc = self._original_rel(src)
                dst = out_dir / arc
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1
            messagebox.showinfo(
                "Files copied",
                f"Copied {copied} files into:\n{out_dir}\n\nStructure mirrors the build root.",
            )
            self.status_var.set(f"Copied {copied} files to {out_dir}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Copy failed", str(exc))

    def _original_rel(self, abs_src: str) -> str:
        """Relative path (original case) of a NEW-build file, for zip/copy arcname."""
        try:
            if self.new_root:
                return str(Path(abs_src).resolve().relative_to(self.new_root)).replace("\\", "/")
        except Exception:
            pass
        return Path(abs_src).name


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
