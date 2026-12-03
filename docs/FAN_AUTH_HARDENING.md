# Fan account auth — hardening and improvements

This document describes how **Beni's Bandcamp Player** hardens Bandcamp login detection, session preservation, and UI consistency after auth transitions. It complements [LOGIN_DETECTION_AND_PRESERVATION.md](LOGIN_DETECTION_AND_PRESERVATION.md), which covers the baseline detection sources and backup file layout.

**Primary implementation:** `modules/player_window.py` (`setup_webengine_storage`, fan state merge/save, theme helpers).  
**UI:** `modules/player_widgets.py` (fan menu), `modules/dialogs.py` (Settings → Advanced).

---

## 1. Goals

| Goal | Approach |
|------|----------|
| Trust the page when it says **logged out** | No long-lived override from `fan_account_last_logged_in` after load settles |
| Avoid **half logged in** UX | Username from cache but follow/wishlist/avatar from a stale DOM read |
| Survive **`webengine_storage` wipe** | AppData backups + optional **Stay Logged In** restore |
| Avoid **restoring every startup** | Probe-first: only overwrite live storage when empty or unhealthy |
| Correct UI after **login / logout** | Invalidate caches, full theme reconcile, mute album theme on auth URLs |
| Less fan-state **noise** | Dedupe concurrent `get_state`, smarter account-button spinner |

---

## 2. User setting: Stay Logged In

**Settings key:** `force_auth_restore_on_startup`  
**Default for new installs:** `false`  
**Label in UI:** “Stay Logged In”

| Location | Behavior |
|----------|----------|
| Fan account menu (when logged in) | Checkable **Stay Logged In** |
| Settings → Advanced | Same flag |
| Hidden dev menu | `Force Auth Restore on Startup` (legacy label, `setVisible(False)`) |

**Tooltip / copy (summary):**

- **On:** On startup, if live cookie storage is **empty or looks broken**, re-apply the saved **known-good** auth backup before WebEngine starts.
- **Off:** Login still persists via normal Chromium cookies between restarts; restore runs only when storage is **fresh** (no session artifacts), not on every launch.

Changing the flag requires an **app restart** (user is prompted).

---

## 3. Auth restore modes

Restore runs in `setup_webengine_storage()` **before** the `QWebEngineProfile` and pages are created.

### 3.1 `fresh-only` (Stay Logged In **off**)

- Restore only when storage looks **unpopulated** (no cookie DB and no meaningful Local Storage / Session Storage / network state).
- Typical case: user deleted `webengine_storage` or first run.

### 3.2 `probe-first` (Stay Logged In **on**)

Decision flow:

```
storage empty / unpopulated?
  yes → restore from backup (reason: fresh_storage)
  no  → live storage healthy?
          yes → SKIP restore (reason: probe_skip_healthy_cookies)
          no  → restore from backup (reason: probe_unhealthy_cookies)
```

**Important:** A healthy normal restart must **not** log `applied saved auth state backup`. Overwriting good live cookies every launch was the original bug (Qt 6.10 often has `Cookies` but no `Local State` at profile root).

### 3.3 Unconditional restore (mid-run)

`_restore_webengine_auth_now()` → `force_unconditional=True` for guarded recovery paths (not used on every startup).

---

## 4. Storage health probe

Implemented as `_auth_cookie_storage_health_detail()` → `(healthy, detail_string)`.

### 4.1 Healthy signals (any one is enough)

1. **Cookie database** — non-empty file at:
   - `webengine_storage/Cookies`, or
   - `webengine_storage/Network/Cookies` (Qt 6.8+ / newer Chromium layouts)
2. **Web storage profile** — `Local Storage/` has content **and** `Network Persistent State` is non-empty
3. **Session storage profile** — `Session Storage/` has content **and** `Network Persistent State` is non-empty

`Local State` at profile root is **not** required for the skip path when a cookie DB exists. It is still **backed up and restored** when present (Windows cookie encryption).

### 4.2 Fresh / unpopulated storage

`_auth_storage_looks_populated()` — false when none of: cookie DB, Local Storage dir, Session Storage dir, or `Network Persistent State`.

Used for `fresh` detection instead of only checking `Cookies` at the root.

### 4.3 Startup log lines

| Line | Meaning |
|------|---------|
| `WebEngine auth restore mode: probe-first (Stay Logged In)` | Flag on |
| `WebEngine auth restore mode: fresh-only` | Flag off |
| `probe-first skip ... [cookies_ok rel=Cookies size=73728]` | Live session OK; no backup apply |
| `probe-first restore ... [cookies_missing local_state=missing ...]` | Unhealthy; will restore |
| `applied saved auth state backup (kind=good)` | Copied from AppData known-good backup |
| `applied saved auth state backup (kind=latest)` | Only if no good backup files exist |
| `WebEngine auth restore: imported N Bandcamp cookie(s) from JSON snapshot` | JSON inject after profile start (§5.6) |
| `WebEngine auth restore: no JSON cookie snapshot in AppData backup yet` | No `bandcamp_cookies.json` in backup yet |

Marker file: `webengine_storage/.auth_restore_attempted` (JSON with `restore_reason`, `health_detail`, `cookies_healthy` when restore was skipped).

---

## 5. Backup and restore paths

### 5.1 Live storage

`{project}/webengine_storage/` — `QWebEngineProfile` persistent path (`BandcampPlayerProfile`).

### 5.2 Backups (outside live storage)

| Kind | Directory (typical) | When written |
|------|---------------------|--------------|
| **latest** | `%AppData%/.../webengine_auth_backup` | Clean exit (`atexit`) |
| **good** | `%AppData%/.../webengine_auth_backup_good` | Confirmed `logged_in=True` (throttled 10 min; immediate on first login in a run) |

### 5.3 Files copied (`_auth_rel_paths`)

- `Local State`, `Cookies`, `Cookies-journal`
- `Network/Cookies`, `Network/Cookies-journal`
- `Network Persistent State`, `TransportSecurity`
- `Local Storage`, `Session Storage`, `IndexedDB`

Additionally, when the WebEngine profile is available, Bandcamp session cookies are exported to **`bandcamp_cookies.json`** in each backup dir (see §5.6).

### 5.4 Restore source priority

1. **good** — if any restore file exists in good backup
2. If good dir exists but is **empty** → **do not** fall back to latest (avoids stale partial snapshots)
3. **latest** — only when good backup dir does not exist

### 5.5 Logout

`_clear_webengine_auth_known_good_backup_now()` removes good + latest backups so a wiped storage cannot resurrect an old session after explicit logout.

### 5.6 JSON cookie snapshot (`bandcamp_cookies.json`)

**Problem (Qt 6.10 / Windows):** Live storage often has `Network/Cookies` on disk but **no** profile-root `Local State` (Chromium encryption keys). Copying the cookie DB alone can look fine in logs yet fail after restart because Qt cannot decrypt the jar.

**Fix:** Export live Bandcamp cookies from `QWebEngineCookieStore` into `bandcamp_cookies.json` in AppData backups, then **import** them via `setCookie()` after the profile starts when `Local State` is missing or cookie storage looks unhealthy.

| Phase | Behavior |
|-------|----------|
| **Save** (exit, known-good after `logged_in=True`) | `export_bandcamp_auth_cookies_json()` writes JSON beside the usual file copies. If sync export returns 0 (e.g. nested event loop during fan save), a **deferred** export runs ~800 ms later. |
| **Startup** (after profile creation) | `import_bandcamp_auth_cookies_json()` reads **good** first, then **latest**. Skipped when `Local State` exists and cookie storage already looks healthy. |
| **Logout** | Backups (including JSON) are wiped with good/latest dirs. |

**Implementation:** `modules/playlist.py` (`export_bandcamp_auth_cookies_json`, `import_bandcamp_auth_cookies_json`); wired in `setup_webengine_storage()` backup/restore.

**Log lines to expect:**

| Line | Meaning |
|------|---------|
| `WebEngine auth backup: saved N Bandcamp cookie(s) to JSON snapshot (Local State missing …)` | Sync export succeeded |
| `… JSON snapshot (deferred; Local State missing …)` | Deferred export succeeded after fan save / exit backup |
| `WebEngine auth restore: imported N Bandcamp cookie(s) from JSON snapshot (kind=good)` | Restart session restored via JSON |
| `WebEngine auth restore: no JSON cookie snapshot in AppData backup yet …` | First run after upgrade, or backup predates JSON — stay logged in once, then quit; **next** restart should import |
| `WebEngine auth backup: Local State missing … (cookies copied; session may not survive …)` | File copies only; JSON export still pending or failed — check for deferred line or restart after one logged-in session |

**Note:** Backups created **before** this feature will not contain JSON until the next logged-in known-good save or clean exit. One full logged-in session after upgrading creates the snapshot used on the following restart.

---

## 6. Fan state: detection and merge

Baseline detection (five album sources, bandcamp.com menubar, trusting logged out) is unchanged; see [LOGIN_DETECTION_AND_PRESERVATION.md](LOGIN_DETECTION_AND_PRESERVATION.md).

### 6.1 Startup grace (narrowed)

**Problem:** After restart, a transient `logged_in=false` DOM read while `fan_account_last_logged_in` still said logged in produced half-logged-in UI.

**Fix:** Grace applies only when **all** of:

- Still inside logged-out grace window (`fan_logged_out_grace_seconds`, default 60s from startup)
- **Load is active** (`_is_startup_load`, `is_loading`, or `_url_we_are_loading`)
- `fan_account_last_logged_in.logged_in` is true
- Not during explicit logout

After the page settles, DOM `logged_out` wins — no permanent override from settings.

### 6.2 Cache invalidation on auth transition

`_invalidate_fan_session_caches_for_auth_transition()`:

- Clears in-memory `_fan_account_state_cache`
- Clears `_fan_refresh_scheduled_for_url`
- Removes `fan_account_state` from settings
- Emits `fan_account_state_changed`

Called on successful login (and related auth transitions).

### 6.3 Explicit logout

- `_explicit_logout_in_progress` blocks grace from fighting logout
- On confirmed logged out: clears `fan_account_last_logged_in` so grace cannot resurrect login on the next read
- Clears known-good WebEngine backups

---

## 7. Fan UI polish (Tier 2)

### 7.1 Concurrent `get_state` dedupe

- `_fan_get_state_inflight` registers one in-flight fetch per album URL base
- Extra callers attach callbacks; one JS run dispatches to all
- Cleared on `fan_account_refresh` and auth transitions

### 7.2 Account button spinner gate

`_fan_should_show_account_loading_spinner()` — spinner only when a **logged-in** fetch is expected (last-known logged in, cache, or post-login force refresh). Logged-out users do not get a spinner on every URL change.

### 7.3 Tooltips

Fan menu and Advanced settings describe probe-first behavior (restore when storage broken, not every restart).

---

## 8. Theme consistency after login / logout

### 8.1 Mute album theme on auth URLs

`_should_mute_album_theme_for_url()` returns true for:

- `_login_in_progress`
- `_logout_restore_pending`
- Bandcamp fan-nav URLs (`is_bandcamp_main_site_fan_nav_url`) — login, logout, discover, etc.

Prevents login page fallback palette from sticking on the player.

### 8.2 Full reapply after auth transition

- `_force_full_theme_reapply()` — clears `_last_applied_palette`, recomputes palette, reapplies all widget styles (bypasses skip caches)
- `_schedule_auth_transition_theme_reconcile()` — coalesced **300 ms** timer after login/logout restore so widgets match album theme once the player URL is back

---

## 9. Validated test matrix (2026-05-30)

| Step | Expected log | Result |
|------|----------------|--------|
| Normal restart, Stay Logged In on | `probe-first skip` + `[cookies_ok ...]` | Pass |
| Second restart (no wipe) | Same skip; no `applied ... backup` | Pass |
| Delete `webengine_storage`, restart | `applied saved auth state backup (kind=good)` | Pass |
| Restart after restore | `probe-first skip` again; still logged in | Pass |

Fan state after each step: `logged_in=True`, correct username, follow/wishlist, avatar.

---

## 10. Syncing between PCs

**`__pycache__` does not cause auth or theme bugs** — it is bytecode only.

If login or fan state differs between machines, sync or compare:

| Artifact | Role |
|----------|------|
| `settings.json` | `force_auth_restore_on_startup`, `fan_account_state`, `fan_account_last_logged_in` |
| `webengine_storage/` | Live Chromium profile (project folder) |
| AppData `webengine_auth_backup_good` | Known-good session snapshot |
| AppData `webengine_auth_backup` | Last-exit snapshot |

Copying only `modules/` without settings or AppData backups will not replicate login on the other PC.

---

## 11. Code map (quick reference)

| Concern | Symbol / area |
|---------|----------------|
| Storage setup + restore | `setup_webengine_storage()` |
| Health probe | `_auth_cookie_storage_health_detail`, `_auth_storage_looks_populated` |
| Restore policy | `_auth_restore_reason_on_startup`, `_maybe_restore_auth_into_storage` |
| Stay Logged In setting | `force_auth_restore_on_startup`, `set_force_auth_restore_on_startup` |
| Fan merge + grace | `_fan_merge_state_and_callback` |
| Cache invalidation | `_invalidate_fan_session_caches_for_auth_transition` |
| get_state dedupe | `_fan_get_state_dedupe_*` |
| Spinner gate | `_fan_should_show_account_loading_spinner`, `_fan_set_account_loading_spinner` |
| Theme after auth | `_should_mute_album_theme_for_url`, `_force_full_theme_reapply`, `_schedule_auth_transition_theme_reconcile` |
| Known-good backup | `_backup_webengine_auth_known_good_now` (from `_fan_save_state_cache` when logged in) |

---

## 12. Possible future work (not implemented)

- First-login opt-in for Stay Logged In
- Post-startup session probe (verify cookies before skipping restore)
- Separate login webview profile (larger architectural change)

---

*Last updated: 2026-05-30 — probe-first health check (Cookies without Local State), Tier 1 auth/theme fixes, Tier 2 dedupe/spinner/tooltips.*
