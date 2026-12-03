# PLAN: Slim enrich_helper.exe (Phase 1)

Status: **Implemented** (Phase 1) — Phase 2 (shared rate budget) deferred  
Parent: `docs/PLAN_helper-process-architecture.md`

---

## Problem

The frozen build launched enrichment by re-invoking **`Beni's Bandcamp Player.exe --helper`**, which:

- Starts the full PyInstaller launcher + `_internal` runtime (heavy RAM/CPU)
- Does **not** load Qt in the helper child, but still pays the full bundle cost
- Uses a **separate in-memory** Bandcamp rate bucket from the GUI (429 risk)

Dev mode felt fine; the packaged `.exe` was laggy and fragile during enrich (URL loads, fan runner spinner).

---

## Phase 1 goal (this change)

Ship a **standalone one-file `enrich_helper.exe`** (mirror `update_helper.exe`):

- Headless: `helper_main` + `enrich_core` + `results_store` only — **no Qt / WebEngine**
- GUI unchanged: badge/popup, Job A monitor, stdin JSON, `results.sqlite` WAL
- Dev: `python enrich_helper.py --db …` (fallback: `bandcamp_pl_gui.py --helper`, `-m modules.helper_main`)

---

## Files

| File | Role |
|------|------|
| `enrich_helper.py` | Thin entry |
| `enrich_helper.spec` | PyInstaller one-file build |
| `enrich_helper_version_info.txt` | Windows file metadata |
| `modules/helper_main.py` | `helper_install_root()` for thumbs/logs in frozen one-file |
| `modules/player_window.py` | `_resolve_enrich_helper_launch()` |
| `Build_Pyinstaller_EXE.bat` | Build step [8/10] |
| `copy_app_to_dist.py` | Verify `enrich_helper.exe` in dist (exe only; `.py` stays in source repo) |

---

## Acceptance criteria (Phase 1)

- [ ] `dist/.../enrich_helper.exe` exists after full build
- [ ] Task Manager shows **enrich_helper.exe**, not a second main player exe
- [ ] Enrich badge/popup works (manual + auto); `Logs/helper.log` heartbeats
- [ ] `.exe` playback/enrich feels stabler vs old `--helper` respawn
- [ ] `python -m pytest tests/test_helper_main.py` passes

---

## Phase 2 (implemented): shared Bandcamp budget

When `results.sqlite` is active (helper enabled), request pacing and 429 cooldown live in the
`meta` row `bandcamp_request_budget` via `modules/bandcamp_shared_budget.py`. Both the GUI and
`enrich_helper.exe` call the same acquire / note-rate-limit hooks in `bandcamp_tralbum_prefetch`.

**Done when:**

- [ ] Helper + GUI enrich no longer double the effective request rate
- [ ] A 429 in either process pauses both until cooldown elapses
- [ ] `python -m pytest tests/test_bandcamp_shared_budget.py` passes

---

## Manual test (dist)

1. Run `Build_Pyinstaller_EXE.bat`
2. Launch `dist/Beni's Bandcamp Player/Beni's Bandcamp Player.exe`
3. Enable helper (default on); start enrich; confirm `enrich_helper.exe` in Task Manager
4. Tail `Logs/helper.log` during a run
5. Compare page-load stability with helper on vs Settings → disable helper
