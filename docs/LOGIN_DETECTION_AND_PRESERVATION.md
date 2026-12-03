# Login Detection and Auth Preservation

This document describes how the Bandcamp Player detects login state and preserves it across storage resets.

---

## 1. Login detection

The app determines whether the user is logged in by running JavaScript on the current Bandcamp page and reading server-rendered data and DOM. The result drives the account menu (logged-in vs logged-out) and follow/wishlist/purchased state.

### 1.1 Trusting the page state

- **Logged out:** When the page reports the user as logged out, the app shows the logged-out state in the account menu. We do not override this with a previously cached “logged in” state.
- **Logged in:** When any of the detection sources below report logged in, we show the logged-in state and update the cache.

### 1.2 Where detection runs

- **Album/track pages:** One JS run on the main web view (same profile as the player) reads all sources below and returns `logged_in`, username, follow/wishlist/purchased in a single result.
- **bandcamp.com (home):** A separate JS run detects login from the menubar (e.g. `button.logged-in-nav`, login link visibility) when the current URL is not an album.

### 1.3 Album/track page: five login sources (mobile view)

The player uses **mobile** Bandcamp pages for the main web view. On album/track pages we check these in order; if **any** reports logged in, we treat the user as logged in. Multiple sources reduce false “logged out” when one is missing or delayed.

| Source | What we read | Logged-in tell |
|--------|----------------|----------------|
| **1. `script[data-fan]`** | JSON in `data-fan` | `logged_in === true`; also `name`, `image_id` for display |
| **2. `#TralbumPage[data-blob]`** | JSON in `data-blob` | `pageContext.identity.isLoggedIn === true`; optional `fanUsername` |
| **3. `#TralbumPageFooter[data-blob]`** | Same blob shape | `pageContext.identity.isLoggedIn === true` |
| **4. `script[data-menubar]`** | JSON in `data-menubar` | `is_logged_in === true`; optional `fan.name`, `fan.photo` |
| **5. DOM fallback** | Buttons / collection div | `button.follow.unfollow` OR `button.wishlist.wishlisted` OR `div.in-your-collection` present ⇒ infer logged in |

- **1** is the primary source; **2–4** are extra mobile album-page tells so we still detect login if `data-fan` is missing or not yet in the DOM (e.g. track pages or slow load).
- **5** runs only when we are still not logged in after 1–4; it infers login from follow/wishlist/purchased UI.

Follow/wishlist/purchased are taken from `script[data-band-follow-info]`, `script[data-tralbum-collect-info]`, and the same DOM elements; the final result is merged and cached for the account menu and follow/wishlist actions.

### 1.4 bandcamp.com (non-album) detection

When the current URL is `https://bandcamp.com` (e.g. after login or on the home page), we run different JS that checks:

- Presence of account-menu elements (e.g. `button.logged-in-nav`, `li.account.pop-up`, `.profile-avatar img`, `[aria-label="Open account menu"]`).
- Absence of a visible “Log in” link (e.g. `a.login-link[href*="bandcamp.com/login"]`).

We treat the user as logged in when the account menu is present and the login link is not visible (or when the URL is `login_confirmed` after email confirmation).

### 1.5 Cache and UI

- The result is stored in `fan_account_state` (and in-memory cache) and is used for the account button/menu and for follow/wishlist.
- When the state changes, we emit `fan_account_state_changed` so the account button and menu refresh.
- We do **not** keep a “last logged in” override: if the page says logged out, we show logged out.

---

## 2. Auth preservation (backup and restore)

To reduce the impact of a wiped or reset WebEngine storage, the app backs up auth-related data and can restore it when storage is empty.

**See also:** [FAN_AUTH_HARDENING.md](FAN_AUTH_HARDENING.md) for **Stay Logged In**, probe-first restore, storage health checks, startup grace, theme-after-login, and the 2026 hardening work.

### 2.1 What is backed up

The same WebEngine profile is used for both login and the player. We copy only a small set of paths that are commonly involved in Bandcamp login/session:

- **Local State** – Needed so restored Cookies remain readable (Chromium encryption keys).
- **Cookies**, **Cookies-journal**
- **Local Storage**, **Session Storage**
- **IndexedDB**

Backups are stored **outside** the main `webengine_storage` directory so they survive a wipe of that folder.

### 2.2 When we backup

| When | Where | Purpose |
|------|--------|--------|
| **On app exit** | `webengine_auth_backup` (“latest”) | At exit we copy the above paths from `webengine_storage` into the “latest” backup dir so the last session is saved. |
| **On confirmed login** | `webengine_auth_backup_good` (“known good”) | When fan state shows `logged_in === true`, we call `_backup_webengine_auth_known_good_now()` and copy the same paths into the “good” backup. Throttled to at most once every 10 minutes. |

So we keep a “latest” backup on every clean exit and a “known good” backup when we have confirmed the user is logged in.

### 2.3 When we restore

- **Before** the WebEngine profile and pages are created, we run `_maybe_restore_auth_into_storage()`.
- **Stay Logged In off (`fresh-only`):** restore when storage looks **unpopulated** (no cookie DB and no meaningful session artifacts).
- **Stay Logged In on (`probe-first`):** restore when storage is unpopulated **or** live storage fails the health probe; **skip** restore when live cookies/storage look healthy (normal restart).
- We try **known good** backup first; if the good dir exists but is empty we **do not** fall back to latest. Otherwise we may use **latest**.
- Marker file `webengine_storage/.auth_restore_attempted` records restore/skip reason for debugging.
- Full policy, health signals, and log lines: [FAN_AUTH_HARDENING.md](FAN_AUTH_HARDENING.md).
- This is best-effort: it often preserves cookie/session-based login after a storage wipe but is not guaranteed (sites can store auth elsewhere).

### 2.4 When we clear the “known good” backup

- On **explicit logout** we call `_clear_webengine_auth_known_good_backup_now()` so the “known good” backup is removed.
- That way, after the user logs out, we won’t restore an old logged-in session the next time storage is wiped.

---

## 3. Login flow and post-login refresh

### 3.1 User-Agent during login

- **Player (normal):** The main web view uses a **mobile** User-Agent (iPhone Safari) so album/track pages use the mobile Bandcamp layout.
- **Login:** When the user opens the in-app login, we switch the same profile to a **desktop** User-Agent (Chrome on Windows), load `bandcamp.com/login`, then restore the saved mobile UA after login or cancel. Using desktop for login avoids Bandcamp treating the request as “iPhone” and sending a suspicious-login email.

So login is established with desktop UA; the same cookies are then used with mobile UA for the player.

### 3.2 After login success

- We save the URL that was current before login (`_last_url_before_login`), then load `bandcamp.com/login`.
- When the login-success poll detects logged in (menubar/account menu and/or `login_confirmed` URL), we:
  - Clear the in-memory fan state cache.
  - Restore the mobile User-Agent.
  - Load the saved URL again (e.g. the album the user was on).
  - After a **3.5 s** delay we call `_do_fan_refresh_after_login_restore()` which runs a **single** fan-state refresh using **that saved URL** (not the current `web_view.url()`), so we don’t run detection against the login page. The account button/menu then update to logged-in without the user opening the menu.

---

## 4. Code locations (summary)

- **Login detection (album/track):** `get_fan_account_menu_state` → `js_album_full` and result handling in `on_album_single_step_result` (`modules/player_window.py`).
- **Login detection (bandcamp.com):** same method → `js_login_only` and `on_login_result`.
- **Trusting logged out:** we no longer override a current `logged_in === false` with a cached “last logged in” state; the merge is direct in `_fan_merge_state_and_callback`.
- **Auth backup/restore:** `setup_webengine_storage()` in `player_window.py`: `_auth_backup_dir`, `_auth_rel_paths`, `_maybe_restore_auth_into_storage()`, `_backup_auth_on_exit`, `_backup_auth_known_good_now`, `_clear_auth_known_good_backup_now`.
- **Known-good backup on confirmed login:** `_fan_merge_state_and_callback` when saving state with `logged_in === true` (throttled).
- **Clear known-good on logout:** `fan_logout` (or the handler that performs logout) calls `_clear_webengine_auth_known_good_now()`.
- **Post-login refresh:** `_on_login_flow_restore(success=True)` schedules `_do_fan_refresh_after_login_restore` at 3.5 s; that method calls `get_fan_account_menu_state(last_url, on_done)` with the restored URL.

---

*Last updated to match the implementation that trusts logged-out state, uses five album-page login tells, and refreshes the account menu after login using the restored URL.*
