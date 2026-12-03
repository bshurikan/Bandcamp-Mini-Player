#!/usr/bin/env python3
"""
Bandcamp Mini Player — standalone update helper.

Run from source:  python update_helper.py <job.json>
Frozen one-file:  update_helper.exe <job.json>

Job file JSON keys:
  mode              (str, optional) "update" (default) or "restart"
  install_root      (str) absolute path to app folder (exe root)
  wait_pid          (int, optional) Windows PID to wait for before modifying files
  shutdown_event    (str, optional) Windows named event signaled when the player has shut down
  shutdown_ready    (str, optional) path to a ready marker file written on shutdown
  download_url      (str) HTTPS URL to the update .zip (update mode only)
  zip_sha256        (str, optional) hex SHA-256 of the zip file; verified after download
  restart_exe       (str) absolute path to Bandcamp Mini Player.exe (or legacy packaged exe) (or python.exe in dev)
  restart_args      (list[str], optional) extra argv after restart_exe (dev source launches)
  silent            (bool, optional) restart mode only; default true hides helper UI
  expected_version  (str, optional) informational only for UI
  release_url       (str, optional) shown in error dialogs
  anchor_x, anchor_y (int, optional) global screen coords of main window center — updater UI is centered there

Tray/window icon at runtime: Logo/update.ico (then Logo/icon.ico); legacy root *.ico supported.

Append-only log: Logs/update_helper_log.txt (under install_root).

After extracting the update ZIP, removes install_root/webengine_storage so the next
launch starts with a clean Chromium profile (login is restored from AppData backup).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def _helper_icon_path(install_root: Path) -> Optional[Path]:
    """Runtime tray/window icon for tk updater (prefer Logo/update.ico)."""
    install_root = install_root.resolve()
    logo = install_root / "Logo"
    for name in ("update.ico", "icon.ico", "bandcamp icon.ico"):
        p = (logo / name).resolve()
        if p.is_file():
            return p
    for name in ("update.ico", "icon.ico"):
        p = (install_root / name).resolve()
        if p.is_file():
            return p
    return None


def _apply_window_icon(win, icon_path: Optional[Path]) -> None:
    if not icon_path or not icon_path.is_file():
        return
    p = str(icon_path)
    if sys.platform == "win32":
        try:
            win.iconbitmap(p)
        except Exception:
            pass


def _place_window_geometry(
    win,
    width: int,
    height: int,
    anchor_x: Optional[int],
    anchor_y: Optional[int],
) -> None:
    win.update_idletasks()
    if anchor_x is not None and anchor_y is not None:
        x = int(anchor_x - width / 2)
        y = int(anchor_y - height / 2)
        if sys.platform == "win32":
            try:
                import ctypes

                user32 = ctypes.windll.user32
                vx = user32.GetSystemMetrics(76)
                vy = user32.GetSystemMetrics(77)
                vw = user32.GetSystemMetrics(78)
                vh = user32.GetSystemMetrics(79)
                x = max(vx, min(x, vx + max(0, vw - width)))
                y = max(vy, min(y, vy + max(0, vh - height)))
            except Exception:
                pass
        win.geometry(f"{width}x{height}+{x}+{y}")
        return
    # No anchor: center on Windows virtual screen (multi-monitor); else primary screen via tk.
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            vx = user32.GetSystemMetrics(76)
            vy = user32.GetSystemMetrics(77)
            vw = user32.GetSystemMetrics(78)
            vh = user32.GetSystemMetrics(79)
            ax = vx + vw // 2
            ay = vy + vh // 2
            x = int(ax - width / 2)
            y = int(ay - height / 2)
            x = max(vx, min(x, vx + max(0, vw - width)))
            y = max(vy, min(y, vy + max(0, vh - height)))
            win.geometry(f"{width}x{height}+{x}+{y}")
            return
        except Exception:
            pass
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    x = max(0, (sw - width) // 2)
    y = max(0, (sh - height) // 2)
    win.geometry(f"{width}x{height}+{x}+{y}")


def _ask_restart_yes_no(parent, title: str, message: str, icon_path: Optional[Path]) -> bool:
    import tkinter as tk
    from tkinter import ttk

    out = [False]
    d = tk.Toplevel(parent)
    d.withdraw()
    d.title(title)
    d.transient(parent)
    d.resizable(False, False)
    _apply_window_icon(d, icon_path)

    frm = ttk.Frame(d, padding=16)
    frm.pack(fill=tk.BOTH, expand=True)
    ttk.Label(frm, text=message, wraplength=440).pack(anchor="w")
    bf = ttk.Frame(frm)
    bf.pack(fill=tk.X, pady=(14, 0))
    row = ttk.Frame(bf)
    row.pack(anchor=tk.CENTER)

    def _yes():
        out[0] = True
        d.destroy()

    def _no():
        out[0] = False
        d.destroy()

    ttk.Button(row, text="Yes", command=_yes).pack(side=tk.LEFT)
    ttk.Button(row, text="No", command=_no).pack(side=tk.LEFT, padx=(10, 0))
    d.protocol("WM_DELETE_WINDOW", _no)
    d.bind("<Return>", lambda _e: _yes())
    d.bind("<Escape>", lambda _e: _no())

    d.update_idletasks()
    w = max(d.winfo_reqwidth(), 360)
    h = d.winfo_reqheight()
    px = parent.winfo_rootx()
    py = parent.winfo_rooty()
    pw = parent.winfo_width()
    ph = parent.winfo_height()
    x = int(px + max(0, (pw - w) / 2))
    y = int(py + max(0, (ph - h) / 2))
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            vx = user32.GetSystemMetrics(76)
            vy = user32.GetSystemMetrics(77)
            vw = user32.GetSystemMetrics(78)
            vh = user32.GetSystemMetrics(79)
            x = max(vx, min(x, vx + max(0, vw - w)))
            y = max(vy, min(y, vy + max(0, vh - h)))
        except Exception:
            pass
    d.geometry(f"{w}x{h}+{x}+{y}")
    d.deiconify()
    try:
        d.grab_set()
    except Exception:
        pass
    try:
        d.lift()
        d.focus_force()
    except Exception:
        pass
    parent.wait_window(d)
    return out[0]


def _log(msg: str, log_path: Optional[Path] = None) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n"
    try:
        sys.stderr.write(line)
    except Exception:
        pass
    if log_path:
        try:
            with open(log_path, "a", encoding="utf-8", errors="replace") as f:
                f.write(line)
        except OSError:
            pass


def _download_file(
    url: str,
    dest: Path,
    progress_cb: Callable[[int, int], None],
    log_path: Optional[Path],
) -> None:
    req = Request(url, headers={"User-Agent": "BandcampMiniPlayerUpdateHelper/1.0"})
    with urlopen(req, timeout=120) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as out:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total > 0:
                    progress_cb(done, total)
                else:
                    progress_cb(done, done)
    if total > 0:
        progress_cb(total, total)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _is_safe_zip_member(install_root: Path, member_name: str) -> Optional[Path]:
    """Return resolved target path under install_root, or None if invalid."""
    if not member_name or member_name.startswith("/") or ".." in member_name.split("/"):
        return None
    parts = Path(member_name).parts
    if any(p == ".." for p in parts):
        return None
    target = (install_root / member_name).resolve()
    root = install_root.resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def _running_helper_path() -> Optional[Path]:
    """Resolved path of this helper process image (skip overwriting ourselves)."""
    try:
        return Path(sys.executable).resolve()
    except OSError:
        return None


def _try_rename_aside(dest: Path, log_path: Optional[Path]) -> bool:
    """
    Move a locked target out of the way so a new file can be written.

    On Windows, a still-mapped PE can often be renamed even when it cannot be
    overwritten in place. Returns True if dest no longer exists afterward.
    """
    if not dest.exists():
        return True
    aside = dest.with_name(dest.name + ".beni_update_old")
    try:
        if aside.exists():
            aside.unlink()
    except OSError as e:
        _log(f"Could not remove prior aside file {aside.name}: {e}", log_path)
    try:
        dest.replace(aside)
        _log(f"Renamed locked file aside: {dest.name} -> {aside.name}", log_path)
        return not dest.exists()
    except OSError as e:
        _log(f"Rename-aside failed for {dest.name}: {e}", log_path)
        return False


def _cleanup_update_aside_files(install_root: Path, log_path: Optional[Path]) -> None:
    """Best-effort delete of *.beni_update_old left by rename-aside."""
    try:
        for p in install_root.rglob("*.beni_update_old"):
            try:
                p.unlink()
                _log(f"Removed aside file: {p.relative_to(install_root)}", log_path)
            except OSError as e:
                _log(f"Left aside file in place ({e}): {p.name}", log_path)
    except OSError as e:
        _log(f"Aside cleanup walk failed: {e}", log_path)


def _apply_zip(zip_path: Path, install_root: Path, log_path: Optional[Path], status_cb: Callable[[str], None]) -> None:
    install_root = install_root.resolve()
    install_root.mkdir(parents=True, exist_ok=True)
    helper_path = _running_helper_path()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        _log(f"Extracting {len(names)} files from {zip_path.name} into {install_root}", log_path)
        for i, name in enumerate(names):
            status_cb(f"Extracting ({i + 1}/{len(names)}): {name}")
            dest = _is_safe_zip_member(install_root, name)
            if dest is None:
                raise ValueError(f"Unsafe or invalid zip path: {name!r}")
            if helper_path is not None:
                try:
                    if dest.resolve() == helper_path:
                        _log(f"Skipping running helper (cannot overwrite self): {name}", log_path)
                        status_cb(f"Skipping ({i + 1}/{len(names)}): {name} (running helper)")
                        continue
                except OSError:
                    pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            info = zf.getinfo(name)
            size = int(getattr(info, "file_size", 0) or 0)
            _log(f"Extract start ({i + 1}/{len(names)}): {name} ({size} bytes) -> {dest}", log_path)
            last_err: Optional[Exception] = None
            renamed_aside = False
            t0 = time.monotonic()
            for attempt in range(40):
                try:
                    with zf.open(name, "r") as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out, length=1024 * 1024)
                    last_err = None
                    break
                except PermissionError as e:
                    last_err = e
                except OSError as e:
                    if getattr(e, "winerror", None) not in (5, 32) and e.errno not in (13, 16):
                        raise
                    last_err = e
                if last_err is not None:
                    if attempt == 0:
                        _log(f"File locked during extract (will retry): {name} ({last_err})", log_path)
                    elif attempt % 5 == 0:
                        _log(
                            f"Still locked ({attempt + 1}/40): {name} ({last_err})",
                            log_path,
                        )
                    status_cb(
                        f"Waiting for lock ({i + 1}/{len(names)}, try {attempt + 1}/40): {name}"
                    )
                    if not renamed_aside and attempt >= 2:
                        if _try_rename_aside(dest, log_path):
                            renamed_aside = True
                            continue
                    time.sleep(min(0.15 + attempt * 0.05, 1.0))
            if last_err is not None:
                raise PermissionError(
                    f"Could not write {dest} - file still in use after retries. "
                    "Close Bandcamp Mini Player and any QtWebEngine processes in Task Manager, then try again."
                ) from last_err
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            _log(f"Extract ok ({i + 1}/{len(names)}): {name} in {elapsed_ms}ms", log_path)
    _cleanup_update_aside_files(install_root, log_path)
    _log("Extract complete", log_path)


def _clear_webengine_storage(install_root: Path, log_path: Optional[Path]) -> bool:
    """Remove Chromium profile dir after an update (auth restores from AppData on next launch)."""
    storage_path = install_root / "webengine_storage"
    if not storage_path.exists():
        _log("webengine_storage not present; nothing to clear", log_path)
        return True
    try:
        shutil.rmtree(storage_path)
        _log(f"Cleared webengine_storage: {storage_path}", log_path)
        return True
    except OSError as e:
        _log(f"Warning: could not clear webengine_storage: {e}", log_path)
        return False


def _clear_instance_lock_before_relaunch(log_path: Optional[Path]) -> None:
    """Remove shared AppData instance.lock so the relaunched player is not blocked."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.path.expanduser("~")
    lock_path = Path(base) / "Bandcamp Mini Player" / "instance.lock"
    legacy_lock = Path(base) / "Beni's Bandcamp Player" / "instance.lock"
    if not lock_path.exists() and legacy_lock.exists():
        lock_path = legacy_lock
    try:
        if lock_path.is_file():
            lock_path.unlink()
            _log(f"Cleared single-instance lock: {lock_path}", log_path)
    except OSError as e:
        _log(f"Warning: could not clear instance.lock: {e}", log_path)


def _launch_player_process(
    restart_exe: Path,
    restart_args: list[str],
    install_root: Path,
    log_path: Optional[Path],
) -> None:
    """Start the player after an update/restart. Prefer ShellExecute on Windows (more reliable for GUI exes)."""
    _clear_instance_lock_before_relaunch(log_path)
    exe = Path(restart_exe).resolve()
    if not exe.is_file():
        raise FileNotFoundError(f"restart_exe not found: {exe}")
    cwd = str(Path(install_root).resolve())
    args = [str(a) for a in restart_args if str(a)]
    _log(f"Launching player: {exe} {' '.join(args)}".rstrip(), log_path)

    if sys.platform == "win32":
        # DETACHED_PROCESS from a one-file helper can fail to surface a GUI child.
        # ShellExecuteW matches Explorer "Open" and reliably starts the player.
        try:
            import ctypes

            params = subprocess.list2cmdline(args) if args else None
            rc = ctypes.windll.shell32.ShellExecuteW(
                None,
                "open",
                str(exe),
                params,
                cwd,
                1,  # SW_SHOWNORMAL
            )
            if int(rc) <= 32:
                raise OSError(f"ShellExecuteW failed (code {int(rc)}) for {exe}")
            _log(f"ShellExecuteW ok (code={int(rc)})", log_path)
            return
        except Exception as e:
            _log(f"ShellExecuteW launch failed, falling back to Popen: {e}", log_path)

    creationflags = 0
    if sys.platform == "win32":
        # Avoid DETACHED_PROCESS for GUI relaunch — it can leave the child invisible/stuck.
        creationflags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [str(exe), *args],
        cwd=cwd,
        close_fds=True,
        creationflags=creationflags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _log("Popen launch issued", log_path)


def _try_acquire_update_helper_mutex(
    install_root: Path, log_path: Optional[Path]
) -> tuple[bool, object | None]:
    """
    Prevent two updaters from running against the same install (Windows named mutex).

    Returns (should_run, handle). On non-Windows always (True, None).
    """
    if sys.platform != "win32":
        return True, None
    try:
        import ctypes

        digest = hashlib.sha1(str(install_root.resolve()).encode("utf-8", errors="replace")).hexdigest()[:16]
        name = f"Local\\BeniBandcampPlayer_UpdateHelper_{digest}"
        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, True, name)
        if not handle:
            return True, None
        err = int(kernel32.GetLastError())
        ERROR_ALREADY_EXISTS = 183
        if err == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            _log(f"Another update helper is already running for this install ({name})", log_path)
            return False, None
        return True, handle
    except Exception as e:
        _log(f"Update helper mutex skipped: {e}", log_path)
        return True, None


def _release_update_helper_mutex(handle: object | None) -> None:
    if not handle or sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.ReleaseMutex(handle)
        ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


def _import_wait_for_player_shutdown():
    try:
        from modules.update_handoff import wait_for_player_shutdown

        return wait_for_player_shutdown
    except ImportError:
        from update_handoff import wait_for_player_shutdown  # type: ignore[no-redef]

        return wait_for_player_shutdown


def _wait_for_player_shutdown_core(
    *,
    wait_pid: int,
    restart_exe: Path,
    shutdown_event: Optional[str],
    shutdown_ready: Optional[str],
    log_path: Optional[Path],
) -> bool:
    if wait_pid <= 0:
        return True
    _log(
        f"Waiting for player shutdown pid={wait_pid} "
        f"event={shutdown_event!r} ready={shutdown_ready!r}",
        log_path,
    )
    wait_for_player_shutdown = _import_wait_for_player_shutdown()

    def _handoff_log(msg: str) -> None:
        _log(msg, log_path)

    return wait_for_player_shutdown(
        wait_pid=wait_pid,
        restart_exe=restart_exe,
        shutdown_event=shutdown_event,
        shutdown_ready=shutdown_ready,
        timeout_sec=120.0,
        log=_handoff_log,
    )


def run_restart_job_silent(job: dict[str, Any], log_path: Optional[Path]) -> int:
    """Wait for player exit and relaunch with no helper UI (settings restart path)."""
    install_root = Path(job["install_root"]).resolve()
    restart_exe = Path(job["restart_exe"]).resolve()
    restart_args = [str(a) for a in (job.get("restart_args") or [])]
    wait_pid = int(job.get("wait_pid") or 0)
    shutdown_event = (job.get("shutdown_event") or "").strip() or None
    shutdown_ready = (job.get("shutdown_ready") or "").strip() or None

    if not restart_exe.is_file():
        raise ValueError(f"restart_exe not found: {restart_exe}")

    _log(f"Restart job (silent) install_root={install_root}", log_path)
    if not _wait_for_player_shutdown_core(
        wait_pid=wait_pid,
        restart_exe=restart_exe,
        shutdown_event=shutdown_event,
        shutdown_ready=shutdown_ready,
        log_path=log_path,
    ):
        _log("Restart job (silent): shutdown wait timed out", log_path)
        return 1
    _launch_player_process(restart_exe, restart_args, install_root, log_path)
    _log("Restart job (silent): launch complete", log_path)
    return 0


def run_restart_job(job: dict[str, Any], log_path: Optional[Path]) -> int:
    if bool(job.get("silent", True)):
        try:
            return run_restart_job_silent(job, log_path)
        except Exception as exc:
            _log(f"Restart job (silent) error: {exc}", log_path)
            return 1

    install_root = Path(job["install_root"]).resolve()
    restart_exe = Path(job["restart_exe"]).resolve()
    restart_args = [str(a) for a in (job.get("restart_args") or [])]
    wait_pid = int(job.get("wait_pid") or 0)
    shutdown_event = (job.get("shutdown_event") or "").strip() or None
    shutdown_ready = (job.get("shutdown_ready") or "").strip() or None

    if not restart_exe.is_file():
        raise ValueError(f"restart_exe not found: {restart_exe}")

    raw_ax = job.get("anchor_x")
    raw_ay = job.get("anchor_y")
    anchor_x = int(raw_ax) if isinstance(raw_ax, (int, float)) else None
    anchor_y = int(raw_ay) if isinstance(raw_ay, (int, float)) else None

    icon_path = _helper_icon_path(install_root)
    _log(f"Restart job start install_root={install_root}", log_path)

    import tkinter as tk
    from tkinter import ttk, messagebox

    root = tk.Tk()
    root.withdraw()
    root.title("Bandcamp Mini Player")
    root.resizable(False, False)
    _apply_window_icon(root, icon_path)

    _win_w = 460
    initial_status = (
        "Waiting for Bandcamp Mini Player to finish closing…"
        if wait_pid
        else "Restarting…"
    )
    status_var = tk.StringVar(value=initial_status)
    prog = ttk.Progressbar(root, length=_win_w - 32, mode="determinate")
    prog.pack(padx=16, pady=(10, 4))
    lbl = ttk.Label(root, textvariable=status_var, wraplength=_win_w - 32)
    lbl.pack(padx=16, pady=(0, 10))
    root.update_idletasks()
    req_w = max(_win_w, root.winfo_reqwidth())
    req_h = root.winfo_reqheight() + 8
    _place_window_geometry(root, req_w, req_h, anchor_x, anchor_y)
    root.deiconify()
    try:
        root.lift()
    except Exception:
        pass

    err_holder: list[Optional[Exception]] = [None]

    def start_idle_pulse() -> None:
        try:
            prog.configure(mode="indeterminate")
            prog.start(14)
        except Exception:
            pass

    def stop_idle_pulse() -> None:
        try:
            prog.stop()
            prog.configure(mode="determinate")
            prog["value"] = 0
        except Exception:
            pass

    def restart_pipeline() -> None:
        try:
            if wait_pid:
                root.after(0, start_idle_pulse)
            if not _wait_for_player_shutdown_core(
                wait_pid=wait_pid,
                restart_exe=restart_exe,
                shutdown_event=shutdown_event,
                shutdown_ready=shutdown_ready,
                log_path=log_path,
            ):
                msg = (
                    "Bandcamp Mini Player did not finish closing in time.\n\n"
                    "Close it in Task Manager, then try again."
                )

                def _timeout_ui() -> None:
                    stop_idle_pulse()
                    err_holder[0] = RuntimeError(msg)
                    messagebox.showerror("Restart", msg, parent=root)
                    root.destroy()

                root.after(0, _timeout_ui)
                return

            root.after(0, stop_idle_pulse)
            root.after(0, lambda: status_var.set("Starting Bandcamp Mini Player…"))
            _launch_player_process(restart_exe, restart_args, install_root, log_path)
            _log("Restart launch complete", log_path)
            root.after(0, root.destroy)
        except Exception as e:
            err_holder[0] = e
            _log(f"Restart error: {e}", log_path)

            def _fatal() -> None:
                stop_idle_pulse()
                messagebox.showerror("Restart failed", str(e), parent=root)
                root.destroy()

            root.after(0, _fatal)

    threading.Thread(target=restart_pipeline, daemon=True).start()
    root.mainloop()
    return 1 if err_holder[0] else 0


def run_update_job(job: dict[str, Any], log_path: Optional[Path]) -> int:
    install_root = Path(job["install_root"]).resolve()
    download_url = str(job["download_url"])
    restart_exe = Path(job["restart_exe"]).resolve()
    wait_pid = int(job.get("wait_pid") or 0)
    shutdown_event = (job.get("shutdown_event") or "").strip() or None
    shutdown_ready = (job.get("shutdown_ready") or "").strip() or None
    zip_sha256 = (job.get("zip_sha256") or "").strip().lower() or None
    expected_version = job.get("expected_version")
    release_url = str(job.get("release_url") or "")

    if not download_url:
        raise ValueError("download_url is empty")
    if not restart_exe.is_file():
        raise ValueError(f"restart_exe not found: {restart_exe}")

    should_run, mutex = _try_acquire_update_helper_mutex(install_root, log_path)
    if not should_run:
        return 0

    try:
        return _run_update_job_body(
            job=job,
            install_root=install_root,
            download_url=download_url,
            restart_exe=restart_exe,
            wait_pid=wait_pid,
            shutdown_event=shutdown_event,
            shutdown_ready=shutdown_ready,
            zip_sha256=zip_sha256,
            expected_version=expected_version,
            release_url=release_url,
            log_path=log_path,
        )
    finally:
        _release_update_helper_mutex(mutex)


def _run_update_job_body(
    *,
    job: dict[str, Any],
    install_root: Path,
    download_url: str,
    restart_exe: Path,
    wait_pid: int,
    shutdown_event: Optional[str],
    shutdown_ready: Optional[str],
    zip_sha256: Optional[str],
    expected_version,
    release_url: str,
    log_path: Optional[Path],
) -> int:
    raw_ax = job.get("anchor_x")
    raw_ay = job.get("anchor_y")
    anchor_x = int(raw_ax) if isinstance(raw_ax, (int, float)) else None
    anchor_y = int(raw_ay) if isinstance(raw_ay, (int, float)) else None

    icon_path = _helper_icon_path(install_root)

    _log(f"Job start install_root={install_root}", log_path)

    import tkinter as tk
    from tkinter import ttk, messagebox

    root = tk.Tk()
    root.withdraw()
    root.title("Bandcamp Mini Player Updater")
    root.resizable(False, False)
    _apply_window_icon(root, icon_path)

    _updater_w = 520
    initial_status = (
        "Waiting for Bandcamp Mini Player to finish closing…"
        if wait_pid
        else "Preparing…"
    )
    status_var = tk.StringVar(value=initial_status)
    prog = ttk.Progressbar(root, length=_updater_w - 32, mode="determinate")
    prog.pack(padx=16, pady=(10, 4))
    lbl = ttk.Label(root, textvariable=status_var, wraplength=_updater_w - 32)
    lbl.pack(padx=16, pady=(0, 10))
    root.update_idletasks()
    req_w = max(_updater_w, root.winfo_reqwidth())
    req_h = root.winfo_reqheight() + 8
    _place_window_geometry(root, req_w, req_h, anchor_x, anchor_y)
    root.deiconify()
    try:
        root.lift()
    except Exception:
        pass

    err_holder: list[Optional[Exception]] = [None]

    def set_progress(done: int, total: int) -> None:
        def _ui():
            if total > 0:
                prog["maximum"] = total
                prog["value"] = min(done, total)
            status_var.set(f"Downloading… {done // (1024 * 1024)} MB" if done else "Downloading…")

        root.after(0, _ui)

    def set_status(text: str) -> None:
        root.after(0, lambda: status_var.set(text))

    def start_idle_pulse() -> None:
        try:
            prog.configure(mode="indeterminate")
            prog.start(14)
        except Exception:
            pass

    def stop_idle_pulse() -> None:
        try:
            prog.stop()
            prog.configure(mode="determinate")
            prog["value"] = 0
        except Exception:
            pass

    def download_install_and_prompt() -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="beni_update_") as td:
                td_path = Path(td)
                zip_path = td_path / "update.zip"
                root.after(0, stop_idle_pulse)
                set_status("Downloading update package…")
                _log(f"Download start: {download_url}", log_path)
                _download_file(download_url, zip_path, set_progress, log_path)
                _log(f"Download complete: {zip_path.stat().st_size} bytes", log_path)
                set_status("Verifying download…")
                if zip_sha256:
                    got = _sha256_file(zip_path)
                    if got.lower() != zip_sha256:
                        raise ValueError(
                            f"Checksum mismatch.\nExpected: {zip_sha256}\nGot: {got}\n\n"
                            "Try again or download manually from the release page."
                        )
                    _log(f"SHA-256 ok: {got}", log_path)
                else:
                    _log("SHA-256 not provided; skipping verify", log_path)
                set_status("Installing files…")
                _apply_zip(zip_path, install_root, log_path, lambda s: root.after(0, lambda t=s: status_var.set(t)))
                set_status("Resetting browser storage…")
                _clear_webengine_storage(install_root, log_path)
                set_status("Update installed.")
                _log("Apply complete", log_path)

            def ask_launch() -> None:
                start_now = False
                try:
                    start_now = bool(
                        _ask_restart_yes_no(
                            root,
                            "Update complete",
                            "The update was installed successfully.\n\n"
                            "Would you like to start Bandcamp Mini Player now?",
                            icon_path,
                        )
                    )
                except Exception as e:
                    _log(f"Restart prompt failed: {e}", log_path)
                # Close the updater UI before relaunch so a stuck grab/wait cannot block us,
                # and so a successful launch is not hidden behind the helper window.
                try:
                    root.destroy()
                except Exception:
                    pass
                if not start_now:
                    _log("User declined post-update relaunch", log_path)
                    return
                try:
                    _launch_player_process(restart_exe, [], install_root, log_path)
                    _log("Post-update relaunch requested", log_path)
                except Exception as e:
                    _log(f"Post-update relaunch failed: {e}", log_path)
                    try:
                        import tkinter as tk
                        from tkinter import messagebox

                        err = tk.Tk()
                        err.withdraw()
                        messagebox.showerror(
                            "Could not start",
                            f"{e}\n\nYou can start Bandcamp Mini Player manually.",
                            parent=err,
                        )
                        err.destroy()
                    except Exception:
                        pass

            root.after(0, ask_launch)
        except (HTTPError, URLError, OSError, ValueError, zipfile.BadZipFile, RuntimeError) as e:
            err_holder[0] = e
            _log(f"Error: {e}", log_path)

            def show_err() -> None:
                stop_idle_pulse()
                extra = f"\n\nRelease page:\n{release_url}" if release_url else ""
                messagebox.showerror(
                    "Update failed",
                    f"{e}{extra}",
                    parent=root,
                )
                root.destroy()

            root.after(0, show_err)

    def wait_then_download_pipeline() -> None:
        try:
            if wait_pid:
                root.after(0, start_idle_pulse)
            if wait_pid and not _wait_for_player_shutdown_core(
                wait_pid=wait_pid,
                restart_exe=restart_exe,
                shutdown_event=shutdown_event,
                shutdown_ready=shutdown_ready,
                log_path=log_path,
            ):
                msg = (
                    "Bandcamp Mini Player did not finish closing in time.\n\n"
                    "Close it in Task Manager, then run the updater again."
                )

                def _timeout_ui() -> None:
                    stop_idle_pulse()
                    err_holder[0] = RuntimeError(msg)
                    messagebox.showerror("Update", msg, parent=root)
                    root.destroy()

                root.after(0, _timeout_ui)
                return
            download_install_and_prompt()
        except Exception as e:
            err_holder[0] = e
            _log(f"Error: {e}", log_path)

            def _fatal() -> None:
                stop_idle_pulse()
                messagebox.showerror("Update failed", str(e), parent=root)
                root.destroy()

            root.after(0, _fatal)

    threading.Thread(target=wait_then_download_pipeline, daemon=True).start()
    root.mainloop()
    if err_holder[0]:
        return 1
    return 0


def run_job(job: dict[str, Any], log_path: Optional[Path]) -> int:
    mode = str(job.get("mode") or "update").strip().lower()
    if mode == "restart":
        return run_restart_job(job, log_path)
    return run_update_job(job, log_path)


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: update_helper.py <job.json>", file=sys.stderr)
        return 2
    job_path = Path(sys.argv[1])
    if not job_path.is_file():
        print(f"Job file not found: {job_path}", file=sys.stderr)
        return 2
    try:
        job = json.loads(job_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"Invalid job JSON: {e}", file=sys.stderr)
        return 2

    log_path = None
    try:
        ir = Path(str(job.get("install_root", ""))).resolve()
        logs_dir = ir / "Logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = logs_dir / "update_helper_log.txt"
    except Exception:
        pass

    code = 1
    try:
        code = run_job(job, log_path)
    finally:
        try:
            if job_path.is_file():
                job_path.unlink()
        except OSError:
            pass
    return code


if __name__ == "__main__":
    raise SystemExit(main())
