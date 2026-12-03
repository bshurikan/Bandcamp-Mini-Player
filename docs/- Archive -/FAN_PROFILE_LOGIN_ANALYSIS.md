# Fan Profile Login & Wishlist/Follow – Analysis & Recommendations

## 1. Current Architecture Summary

### 1.1 Components

- **Player profile** (`webengine_profile`): Used only by the main player webview. Stays logged out. Has `BandcampResourceInterceptor`; storage under app dir.
- **Fan profile** (`webengine_fan_profile`): Separate `QWebEngineProfile("BandcampFanProfile")` used for:
  - **Login dialog**: `BandcampLoginDialog` uses a `QWebEnginePage(fan_profile)` to load `bandcamp.com/login`. User logs in (or pastes email confirmation link). Dialog polls for `button.logged-in-nav` and closes on success.
  - **Runner page**: A hidden `QWebEnginePage(fan_profile)` (`_fan_runner_page`) used to load URLs and run JS to read/write follow/wishlist state. Same profile → same cookies as the login dialog.
- **Storage**: Fan profile uses a fixed path under the app root (`Bandcamp Player/fan_profile`) with persistent cookies and disk cache so login survives restarts.
- **User agent**: Fan profile uses desktop UA (`_fan_desktop_ua`) for both login and runner so selectors match desktop Bandcamp.

### 1.2 Flow After Login

1. User clicks Account → Login → `BandcampLoginDialog` opens with `bandcamp.com/login` in the fan profile.
2. User logs in; dialog detects logged-in DOM and calls `accept()`.
3. `_on_fan_login_success()` runs: sets `_fan_runner_current_url = None`, calls `_sync_fan_runner_to_player_url()`.
4. Runner loads the **current player URL** (album page) so it’s on the same page with the same session.
5. When the user opens the Account menu, `get_fan_account_menu_state(current_url)` is called (or cached state is used).

### 1.3 How Menu State Is Computed (`get_fan_account_menu_state`)

- **If URL is an album** (two-step):
  1. **Step 1**: Load `https://bandcamp.com` in the runner, wait 900 ms, run `js_login_only` → get `logged_in`, `username`, etc. from desktop homepage DOM.
  2. **Step 2**: Load the album URL in the runner, wait 1200 ms, run `js_album_follow_wishlist_only` → get `following`, `wishlisted` from album page DOM.
- **If URL is not an album**: Only step 1 (bandcamp.com) for login state.

Menu items **Follow artist** and **Wishlist album** are **enabled only when `state["logged_in"]` is True** (see `_build_account_menu` in `player_widgets.py`). If they stay greyed out, the app is receiving `logged_in: False` (or the menu is using cached state that still has `logged_in: False`).

### 1.4 Selectors in Use

- **Login (desktop)**  
  - Logged in: `button.logged-in-nav`, `.account.pop-up button.logged-in-nav`, `.account.pop-up .profile-avatar img`, `[aria-label="Open account menu"]`.  
  - Logged out: `li[data-test="mb-login"] a.login-link`, `a.login-link[href*="bandcamp.com/login"]`.  
  - Logic: `logged_in = !!loggedInBtn && !loginVisible`.
- **Album page (desktop)**  
  - Follow: `button#follow-unfollow.follow-unfollow`, class `following` when active.  
  - Wishlist: `li#collect-item`, class `wishlisted` when active.

### 1.5 Session lifetime (how long login lasts)

- **Controlled by Bandcamp**: Cookie expiry is set by Bandcamp’s servers (e.g. session cookie or “remember me” with a long expiry). The app cannot extend that; we only store what Bandcamp sends.
- **What we do to preserve it**:
  - Fan profile uses **persistent storage** (`setPersistentStoragePath` + `setCachePath`) and **ForcePersistentCookies** so cookies are written to disk and survive app restarts.
  - We do **not** clear the fan profile’s HTTP cache or cookies anywhere (only the main player profile’s cache is cleared on startup / via “Clear cache”).
  - Optional: fan profile uses a larger disk HTTP cache (`setHttpCacheMaximumSize`) so profile data is less likely to be evicted.
- **Result**: Login lasts as long as Bandcamp’s cookie expiry (often days or longer if “remember me” is used). Restarting the app does not log the user out as long as the fan profile directory is writable and not deleted.

---

## 2. Why Follow/Wishlist Stay Greyed Out

The menu disables Follow and Wishlist when **not** logged in. So the observed behaviour means one or more of:

1. **`logged_in` is false after login**  
   - Step 1 (bandcamp.com in runner) returns `logged_in: false`, so the menu keeps Follow/Wishlist disabled.
2. **Stale cache**  
   - Menu is built from `get_fan_account_menu_cached_state(album_url)` first; if cache still has `logged_in: false` and isn’t invalidated after login, the menu will show greyed out until a full refresh.
3. **Wrong URL / timing**  
   - Runner not on the right URL when state is read, or JS runs before Bandcamp has rendered the logged-in UI (timing).

Below we focus on why **step 1** might report `logged_in: false` even after a successful login.

---

## 3. Root-Cause Candidates

### 3.1 Selector / DOM Mismatch (High Likelihood)

Bandcamp can change class names, `data-test` attributes, or structure. If they did:

- The “logged in” selectors might not match any element → `loggedInBtn` is null → `logged_in` false.
- The “logged out” selector might still match a hidden element → `loginVisible` true → again `logged_in` false.

So the runner could be correctly logged in (cookies set) but our JS would still report logged out.

**Check**: Use Fan DevTools (see below) and run the same selectors on the runner after it has loaded `https://bandcamp.com` post-login.

### 3.2 Timing (Medium Likelihood)

- Step 1 uses a **900 ms** delay after `loadFinished` for bandcamp.com before running `js_login_only`.
- Bandcamp may render the menubar / account area later (e.g. after extra JS or API calls). If our script runs too early, `button.logged-in-nav` (and similar) might not exist yet.

**Check**: In Fan DevTools, after the runner loads bandcamp.com, wait 2–3 seconds and run the login-check snippet in the console. If it then returns true, increasing the delay (e.g. to 1500–2000 ms) for bandcamp.com in `_fan_load_url_then_run` is a good fix.

### 3.3 Cookie / Session (Lower Likelihood)

- Qt WebEngine shares cookies by **profile**; the login dialog and runner share `webengine_fan_profile`, so the same cookies should be sent when the runner loads bandcamp.com.
- Fan profile uses `ForcePersistentCookies` and a persistent storage path; no interceptor is applied to the fan profile, so login requests aren’t blocked.

If cookies were wrong, the user wouldn’t see a logged-in state in the login dialog either. So if the dialog correctly detects login and closes, cookies are likely set; the issue is more likely DOM/timing on the runner.

### 3.4 Visibility / Focus (Possible but Uncommon)

- A hidden `QWebEnginePage` may have `document.hidden === true` and `document.hasFocus() === false`.
- Some sites disable buttons or hide UI until the page is “visible” or “focused”. If Bandcamp did that for the menubar, the logged-in elements might not be present or might be hidden in the DOM when we run our script.

**Check**: In Fan DevTools, from the runner page run `document.hidden` and `document.hasFocus()`. If Bandcamp’s DOM depends on these, we may need to either give the runner a brief moment of “visibility” (e.g. open a tiny window or use a different approach) or rely on a different way to detect login (e.g. cookie or a known element that’s always present when logged in).

### 3.5 Race Between Sync and Menu Open

- After login, `_sync_fan_runner_to_player_url()` loads the **album** URL in the runner.
- If the user opens the Account menu **before** sync finishes, or if `get_fan_account_menu_state` is called and immediately does step 1 (load bandcamp.com), it overwrites the runner’s URL and runs the two-step flow. That’s by design.
- Possible subtlety: if the menu is built from **cache** and the cache wasn’t updated after login (e.g. no refresh triggered), the user would still see old state. So ensure after login we either invalidate cache for the current album or trigger a refresh so the next menu open uses fresh state.

---

## 4. Debugging Steps (Using What You Have)

### 4.1 Logs

- The code already logs `[Fan]` messages and `_debug` from the JS (e.g. `has_logged_in_nav`, `has_login_item`, `login_visible`, `has_follow_btn`, `has_wishlist_li`, `url`).
- **Where**: Check `Logs/error_log.txt` (and any console if you run from a terminal). Look for:
  - After opening the menu or after login: “get_state step1 (bandcamp.com) raw result” and “DOM bandcamp.com: has_logged_in_nav=… has_login_item=… login_visible=…”
  - For album step: “get_state step2 (album) follow=… wishlist=… url=…”
- **Interpretation**:
  - If `has_logged_in_nav` is False on bandcamp.com after you know you’re logged in → selectors or timing.
  - If `has_follow_btn` or `has_wishlist_li` is False on the album URL → album page selectors or layout (e.g. desktop vs mobile).

### 4.2 Fan DevTools

- Menu → **Developer Tools (Fan profile)**. This attaches DevTools to the **runner** page (the hidden page that loads bandcamp.com and the album URL).
- **Workflow**:
  1. Log in via the login dialog and close it.
  2. Open Developer Tools (Fan profile). Leave it open.
  3. Trigger a state refresh: e.g. open Account menu (so `get_fan_account_menu_state` runs) or wait for runner sync after login.
  4. In DevTools, check the **Elements** panel: which URL is the runner on? Is it bandcamp.com or the album?
  5. On the **Console**, run the same logic as the app (e.g. paste a minimal version of `js_login_only` or the selectors) and see what you get.
  6. If the runner is on an album page, run the follow/wishlist selectors (`button#follow-unfollow`, `li#collect-item`) and see if they exist and have the expected classes.

This will tell you definitively whether the problem is selectors, timing, or something else (e.g. visibility).

### 4.3 Quick Selector Check in Console (Fan DevTools, runner on bandcamp.com)

Run something like:

```javascript
(function() {
  var loginLink = document.querySelector('li[data-test="mb-login"] a.login-link') ||
                  document.querySelector('a.login-link[href*="bandcamp.com/login"]');
  var loggedInBtn = document.querySelector('button.logged-in-nav') ||
                    document.querySelector('.account.pop-up button.logged-in-nav') ||
                    document.querySelector('.account.pop-up .profile-avatar img');
  console.log('loginLink', loginLink, 'visible', loginLink && loginLink.offsetParent !== null);
  console.log('loggedInBtn', loggedInBtn, 'visible', loggedInBtn && loggedInBtn.offsetParent !== null);
  return { hasLogin: !!loginLink, hasLoggedIn: !!loggedInBtn };
})();
```

If `loggedInBtn` is null after a clear login, selectors or timing need to be updated.

---

## 5. Recommendations

### 5.1 Verify and Fix Selectors (High Priority)

- **Bandcamp.com (login state)**  
  - With Fan DevTools, load the runner to `https://bandcamp.com` after logging in (e.g. by opening the Account menu to trigger get_state).  
  - Inspect the menubar / account area and note the actual classes, `data-test` attributes, and structure for “logged in” and “login” links.  
  - Update `js_login_only` and the login-dialog poll script in `BandcampLoginDialog` to use the current selectors. Add fallbacks (e.g. by aria-label or other stable attributes) if available.

- **Album page (follow/wishlist)**  
  - In Fan DevTools, load the runner to a real album URL (desktop UA).  
  - Find the actual follow button and wishlist element (e.g. “heart” / collect).  
  - Update `js_album_follow_wishlist_only`, `fan_toggle_follow`, and `fan_toggle_wishlist` to use the correct selectors (and confirm desktop layout is what the runner sees).

### 5.2 Increase Delays for bandcamp.com / Album (Quick Win)

- In `_fan_load_url_then_run`, the delay for `https://bandcamp.com` is 900 ms; for other URLs (e.g. album) it’s 1200 ms.  
- Try increasing bandcamp.com to **1500–2000 ms** so the desktop menubar has time to render.  
- If step 2 (album) often returns `has_follow_btn: false`, try increasing the album delay to **1800–2000 ms**.

### 5.3 Invalidate Cache and Refresh After Login (High Priority)

- In `_on_fan_login_success`, after `_sync_fan_runner_to_player_url()`, either:
  - Clear or invalidate the fan account state cache for the current album (e.g. set `_fan_account_state_cache["last_album_url"] = ""` or clear the cache so the next menu open does a full fetch), and/or  
  - Trigger a single `get_fan_account_menu_state(current_url, ...)` and then `_fan_save_state_cache(state)` in the callback so the cache is updated with `logged_in: true` and the latest follow/wishlist state.  
- That way the next time the user opens the Account menu, they either get fresh state or an updated cache that already reflects “logged in”.

### 5.4 Optional: Small Visible “Fan” Window for Debugging

- If you suspect visibility/focus, you could add a **debug option**: a small, visible `QWebEngineView` that uses the same fan profile and loads the same URL as the runner (or a clone of the runner page).  
- Then you can see exactly what the fan profile sees and whether the buttons are present and enabled when the window is visible. This is only for diagnosis; the long-term fix would be selector/timing or a different way to detect login.

### 5.5 Fallback: “Open in browser” for Follow/Wishlist

- As a fallback UX: add menu actions like “Follow artist (open in browser)” / “Wishlist album (open in browser)” that open the current album URL in the system browser (where the user may already be logged in).  
- This doesn’t fix the in-app flow but gives users a reliable way to follow/wishlist until the fan runner flow is robust.

### 5.6 Consider Reading Login State from Cookies (Advanced)

- If Bandcamp sets a well-known cookie when logged in (e.g. a session or “user” cookie), you could try reading it via `QWebEngineProfile::cookieStore()` (or by running JS `document.cookie` on a bandcamp.com load) and use that as a fallback for `logged_in` when DOM selectors fail.  
- This is more fragile (cookie names can change) but can help when the DOM is late or different.

---

## 6. Summary

- **Why Follow/Wishlist are greyed out**: The menu enables them only when `logged_in` is true. So the runner’s step 1 (bandcamp.com) is likely returning `logged_in: false` or the menu is showing stale cached state.
- **Most likely causes**: (1) Bandcamp’s DOM no longer matches the current selectors, or (2) the 900 ms delay is too short for the desktop menubar to appear, or (3) cache not updated after login.
- **Next steps**: Use Fan DevTools and logs to confirm selectors and timing on bandcamp.com and on an album page; update selectors and delays; invalidate/refresh fan state cache after login so the next menu open shows Follow and Wishlist enabled.

No documentation changes were made to the app itself; this file is for analysis and implementation guidance only.
