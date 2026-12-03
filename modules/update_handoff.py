"""
Explicit cross-process handoff for in-app updates (Windows).

The main app creates a named event + ready marker before starting update_helper.exe,
signals both at the end of PlayerWindow.closeEvent (and again from aboutToQuit as a
fallback) when shutting down for an update. The helper waits for that handoff, then
waits until install-folder processes (especially QtWebEngineProcess) release ``_internal``
before extracting files.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

_LOG_CB = Callable[[str], None]


def handoff_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.path.expanduser("~")
    try:
        from modules.app_constants import APP_LOCK_DIR_NAME, APP_LOCK_DIR_NAME_LEGACY
    except Exception:
        APP_LOCK_DIR_NAME = "Bandcamp Mini Player"
        APP_LOCK_DIR_NAME_LEGACY = "Beni's Bandcamp Player"
    primary = Path(base) / APP_LOCK_DIR_NAME
    legacy = Path(base) / APP_LOCK_DIR_NAME_LEGACY
    # Prefer the rebranded folder; fall back so in-flight updates still find a ready marker.
    return primary if primary.exists() or not legacy.exists() else legacy


def shutdown_ready_path() -> Path:
    return handoff_data_dir() / "update_shutdown.ready"


def shutdown_event_name(pid: int) -> str:
    return f"Global\\BeniBandcampPlayer_UpdateShutdown_{int(pid)}"


def clear_stale_shutdown_handoff() -> None:
    """Remove leftover ready marker from a crashed or interrupted update."""
    try:
        shutdown_ready_path().unlink(missing_ok=True)
    except OSError:
        pass


def create_shutdown_handoff(pid: int) -> tuple[str, Path]:
    """Create a manual-reset Windows event (initially nonsignaled) for this update."""
    event_name = shutdown_event_name(pid)
    ready_path = shutdown_ready_path()
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateEventW(None, True, False, event_name)
    return event_name, ready_path


def signal_shutdown_ready(
    event_name: Optional[str],
    ready_path: Path,
    pid: int,
) -> None:
    """Called from the main app when shutdown for an in-app update is complete."""
    try:
        ready_path.parent.mkdir(parents=True, exist_ok=True)
        ready_path.write_text(f"{int(pid)}\n{time.time():.3f}\n", encoding="utf-8")
    except OSError:
        pass
    if not event_name or sys.platform != "win32":
        return
    import ctypes

    kernel32 = ctypes.windll.kernel32
    EVENT_MODIFY_STATE = 0x0002
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, event_name)
    if h:
        try:
            kernel32.SetEvent(h)
        finally:
            kernel32.CloseHandle(h)


def _noop_log(_msg: str) -> None:
    pass


def _win_process_image_path(pid: int) -> Optional[str]:
    if sys.platform != "win32" or pid <= 0:
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid))
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if hasattr(kernel32, "QueryFullProcessImageNameW"):
            if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return None
            return buf.value
        return None
    finally:
        kernel32.CloseHandle(h)


def _pid_is_target_player(pid: int, restart_exe: Path) -> bool:
    """True while `pid` is still our player executable (guards Windows PID reuse)."""
    if pid <= 0:
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    h = kernel32.OpenProcess(SYNCHRONIZE, False, wintypes.DWORD(pid))
    if not h:
        return False
    kernel32.CloseHandle(h)
    image = _win_process_image_path(pid)
    if not image:
        return True
    try:
        return Path(image).resolve() == restart_exe.resolve()
    except OSError:
        return True


def _shutdown_event_signaled(event_name: Optional[str]) -> bool:
    if not event_name or sys.platform != "win32":
        return False
    import ctypes

    kernel32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    WAIT_OBJECT_0 = 0x00000000
    h = kernel32.OpenEventW(SYNCHRONIZE, False, event_name)
    if not h:
        return False
    try:
        return kernel32.WaitForSingleObject(h, 0) == WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(h)


def _ready_file_matches(ready_path: Path, wait_pid: int) -> bool:
    if not ready_path.is_file():
        return False
    try:
        first = ready_path.read_text(encoding="utf-8").splitlines()[0].strip()
        return first == str(int(wait_pid))
    except (OSError, ValueError, IndexError):
        return ready_path.is_file()


def _path_is_under_install(path: Path, install_root: Path) -> bool:
    try:
        path.resolve().relative_to(install_root.resolve())
        return True
    except ValueError:
        return False


def _win_pids_running_from_install_root(install_root: Path) -> list[tuple[int, str]]:
    """Return (pid, exe_basename) for processes whose image lives under install_root."""
    if sys.platform != "win32":
        return []
    install_root = install_root.resolve()
    out: list[tuple[int, str]] = []
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    kernel32 = ctypes.windll.kernel32
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return []
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(pe)):
            return []
        while True:
            pid = int(pe.th32ProcessID)
            if pid > 0:
                image = _win_process_image_path(pid)
                if image:
                    try:
                        image_path = Path(image).resolve()
                    except OSError:
                        image_path = None
                    if image_path is not None and (
                        image_path == install_root
                        or _path_is_under_install(image_path, install_root)
                    ):
                        out.append((pid, image_path.name))
            if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                break
    finally:
        kernel32.CloseHandle(snap)
    return out


def _terminate_win_pid(pid: int) -> None:
    if sys.platform != "win32" or pid <= 0:
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    PROCESS_TERMINATE = 0x0001
    h = kernel32.OpenProcess(PROCESS_TERMINATE, False, wintypes.DWORD(pid))
    if not h:
        return
    try:
        kernel32.TerminateProcess(h, 1)
    finally:
        kernel32.CloseHandle(h)


_LINGERING_INSTALL_EXE_NAMES = frozenset(
    {
        "qtwebengineprocess.exe",
        "bandcamp_player_hotkeys.exe",
        "enrich_helper.exe",
    }
)


def _probe_install_folder_writable(install_root: Path) -> bool:
    """Best-effort check that PyInstaller ``_internal`` (or install root) is not locked."""
    install_root = install_root.resolve()
    probe_dir = install_root / "_internal"
    if not probe_dir.is_dir():
        probe_dir = install_root
    probe = probe_dir / ".beni_update_probe"
    try:
        with open(probe, "xb") as f:
            f.write(b"1")
        probe.unlink(missing_ok=True)
        return True
    except FileExistsError:
        try:
            probe.unlink(missing_ok=True)
            with open(probe, "xb") as f:
                f.write(b"1")
            probe.unlink(missing_ok=True)
            return True
        except OSError:
            return False
    except OSError:
        return False


def _probe_file_overwriteable(path: Path) -> bool:
    """True if path is missing or can be opened for write (without truncating on failure)."""
    if not path.exists():
        return True
    try:
        # r+b avoids truncating if we only want a lock probe; still proves write access.
        with open(path, "r+b"):
            pass
        return True
    except OSError:
        return False


def wait_for_install_files_unlocked(
    *,
    install_root: Path,
    restart_exe: Path,
    wait_pid: int = 0,
    timeout_sec: float = 45.0,
    log: _LOG_CB = _noop_log,
) -> bool:
    """
  After the player shutdown handoff, wait until install-folder children release file locks.

  QtWebEngineProcess often outlives the main exe briefly and pins DLLs under ``_internal``.
  """
    if sys.platform != "win32":
        time.sleep(0.5)
        return True

    install_root = install_root.resolve()
    restart_exe = restart_exe.resolve()
    our_pid = os.getpid()
    deadline = time.monotonic() + max(5.0, float(timeout_sec))
    logged_wait = False
    terminate_deadline = time.monotonic() + min(12.0, max(5.0, float(timeout_sec) * 0.35))

    while time.monotonic() < deadline:
        folder_ok = _probe_install_folder_writable(install_root)
        exe_ok = _probe_file_overwriteable(restart_exe)
        if folder_ok and exe_ok:
            return True
        if folder_ok and not exe_ok and not logged_wait:
            log(
                f"Install folder writable but main exe still locked "
                f"(will keep waiting briefly): {restart_exe.name}"
            )
            logged_wait = True

        blockers: list[tuple[int, str]] = []
        for pid, name in _win_pids_running_from_install_root(install_root):
            if pid in (our_pid, wait_pid):
                continue
            low = name.casefold()
            if low in _LINGERING_INSTALL_EXE_NAMES:
                blockers.append((pid, name))
                continue
            try:
                if Path(restart_exe).name.casefold() == low:
                    blockers.append((pid, name))
            except OSError:
                blockers.append((pid, name))

        if blockers:
            if not logged_wait:
                names = ", ".join(sorted({n for _, n in blockers}))
                log(f"Waiting for install processes to exit: {names}")
                logged_wait = True
            if time.monotonic() >= terminate_deadline:
                for pid, name in blockers:
                    log(f"Terminating lingering install process {name} pid={pid}")
                    _terminate_win_pid(pid)
                terminate_deadline = time.monotonic() + 3600.0
            time.sleep(0.35)
            continue

        time.sleep(0.25)

    folder_ok = _probe_install_folder_writable(install_root)
    exe_ok = _probe_file_overwriteable(restart_exe)
    if folder_ok and exe_ok:
        return True
    if folder_ok:
        # Extract can still rename-aside a locked PE; do not hard-fail here.
        log(
            f"Proceeding with extract despite locked main exe after {timeout_sec:.0f}s "
            f"({restart_exe.name})"
        )
        return True
    log(
        f"Install folder still locked after {timeout_sec:.0f}s "
        f"(folder_ok={folder_ok} exe_ok={exe_ok} root={install_root})"
    )
    return False


def wait_for_player_shutdown(
    *,
    wait_pid: int,
    restart_exe: Path,
    shutdown_event: Optional[str] = None,
    shutdown_ready: Optional[str] = None,
    timeout_sec: float = 120.0,
    log: _LOG_CB = _noop_log,
) -> bool:
    """
    Wait until the player has explicitly handed off, or is no longer running.

    Returns True when safe to modify install files.
    """
    if wait_pid <= 0:
        if sys.platform != "win32":
            time.sleep(1.0)
            return True
        return wait_for_install_files_unlocked(
            install_root=restart_exe.resolve().parent,
            restart_exe=restart_exe,
            wait_pid=0,
            timeout_sec=30.0,
            log=log,
        )

    ready_path = Path(shutdown_ready) if shutdown_ready else shutdown_ready_path()
    restart_exe = restart_exe.resolve()
    install_root = restart_exe.parent
    deadline = time.monotonic() + timeout_sec
    logged_event = False
    logged_ready = False
    logged_gone = False
    shutdown_ok = False

    while time.monotonic() < deadline:
        if _ready_file_matches(ready_path, wait_pid):
            if not logged_ready:
                log(f"Shutdown ready file present ({ready_path})")
                logged_ready = True
            shutdown_ok = True
            break
        if _shutdown_event_signaled(shutdown_event):
            if not logged_event:
                log(f"Shutdown event signaled ({shutdown_event})")
                logged_event = True
            shutdown_ok = True
            break
        if not _pid_is_target_player(wait_pid, restart_exe):
            if not logged_gone:
                log(f"PID {wait_pid} is gone or no longer {restart_exe.name}")
                logged_gone = True
            shutdown_ok = True
            break
        time.sleep(0.25)

    if not shutdown_ok:
        log(f"Timeout waiting for player shutdown (pid={wait_pid})")
        return False

    remaining = max(8.0, deadline - time.monotonic())
    if not wait_for_install_files_unlocked(
        install_root=install_root,
        restart_exe=restart_exe,
        wait_pid=wait_pid,
        timeout_sec=min(60.0, remaining),
        log=log,
    ):
        return False
    return True
