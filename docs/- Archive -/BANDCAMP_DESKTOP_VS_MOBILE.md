# Bandcamp desktop vs mobile – research and recommendations

## Current app behavior

| Use case | Version used | Where |
|----------|--------------|--------|
| **Album page player** (web_view) | **Mobile** UA | `player_window.py`: mobile UA set on `web_view.page().profile()` |
| **Metadata** (artist, album, cover) | Same as player → **mobile** | `extract_metadata_from_page()` runs in `web_view` (mobile page); selectors: `.tralbum-name`, `.tralbum-artist`, `#tralbum-art-carousel` |
| **Login, wishlist, follow** | **Desktop** UA | Fan profile + runner use `_fan_desktop_ua`; selectors: `.logged-in-nav`, `.profile-avatar`, `button#follow-unfollow`, `li#collect-item` |
| **Album themes** (colors) | **Desktop only** | `_sample_album_colors()` fetches same URL with desktop UA via `urllib`; comment: "mobile page has no artist colors". Parses `#pgBd`, `custom-design-rules-style`, `data-design` from desktop HTML. |

So today: **player + metadata = mobile**, **login/follow/wishlist + theme = desktop**.

---

## Results from research script (album page fetch)

Running `bandcamp_desktop_vs_mobile_research.py` on a real album URL (first ~600KB of HTML):

| Metric | Desktop | Mobile |
|--------|---------|--------|
| **Response size** | 260,618 bytes | 219,730 bytes |
| **Difference** | +40,888 bytes (desktop heavier) | |

**Markers present in initial HTML:**

| Marker | Desktop | Mobile | Implication |
|--------|---------|--------|-------------|
| **Player / layout** | | | |
| tralbum-art-carousel | no | **yes** | Player + cover art DOM is on **mobile** page. |
| p-tralbum-page | no | **yes** | Mobile uses this main container. |
| pgBd | **yes** | no | Desktop uses #pgBd (theme/layout). |
| play_status | **yes** | no | Track state class is desktop-only in initial HTML. |
| data-bind | yes | yes | Both have bindings. |
| **Metadata** | | | |
| tralbum-name | no | **yes** | Artist/album titles only in **mobile** HTML. |
| tralbum-artist | no | **yes** | |
| **Follow / wishlist** | | | |
| follow-unfollow | **yes** | no | Follow/wishlist controls only in **desktop** HTML. |
| collect-item | **yes** | no | |
| logged-in-nav / profile-avatar | no | no | Likely injected by JS when logged in. |
| **Album theme** | | | |
| custom-design-rules-style | **yes** | no | Theme colors only in **desktop** HTML. |
| data-design | **yes** | no | |

**Takeaway:** Bandcamp serves different HTML per UA. Mobile has the player layout and metadata selectors we use; desktop has follow/wishlist and theme. Our current split (player + metadata = mobile, fan + theme = desktop) matches what the site actually sends.

---

## 1. Loading the album page player and interacting with it

- **Current:** Mobile UA. Player JS targets both mobile and desktop DOM:
  - Mobile: `.playable` class, `data-bind="click: playTrack"` on `.info`.
  - Desktop: `#play_status`, track link in `.info a[href*='/track/']`, `main#p-tralbum-page`, `.p-tralbum-page-container`, `#tralbum-art-carousel`, `#pgBd`.
- **Conclusion:** The research script confirms that **mobile** HTML contains `tralbum-art-carousel` and `p-tralbum-page` (player/cover layout); desktop initial HTML does not. So the player must use mobile UA for our selectors to be present. Mobile is also ~41KB smaller per page.
- **Recommendation:** **Keep the player on mobile.** Required for our player/layout selectors; desktop would need different selectors and is heavier.

---

## 2. Extracting metadata

- **Current:** Metadata is read from the **same page** as the player (mobile) via `runJavaScript`: `.tralbum-name`, `.tralbum-artist`, `#tralbum-art-carousel` (and img src).
- **Research result:** The script shows `tralbum-name` and `tralbum-artist` appear only in **mobile** HTML; desktop initial HTML does not contain them. So metadata must be read from the mobile page (or we’d need to find desktop equivalents).
- **Recommendation:** Keep reading metadata from the current (mobile) page. If metadata is ever missing, consider a desktop fetch fallback (desktop may inject those later via JS; we only checked initial HTML).

---

## 3. Login, wishlist, and follow

- **Current:** Fan profile and runner use **desktop** UA. All selectors are desktop:
  - Login: `.logged-in-nav`, `.account.pop-up`, `.profile-avatar`, `a.login-link`, etc.
  - Follow: `button#follow-unfollow.follow-unfollow`, class `following`.
  - Wishlist: `li#collect-item`, class `wishlisted`.
- **Research result:** The script confirms `follow-unfollow` and `collect-item` appear only in **desktop** HTML; mobile does not have them in the initial response.
- **Recommendation:** **Keep login, wishlist, and follow on desktop.** Mobile doesn’t send these controls in the HTML we checked.

---

## 4. Album themes (colors)

- **Current:** Desktop only. We fetch the album URL with desktop UA and parse `#pgBd`, `custom-design-rules-style`, and `data-design` from the HTML. Comment in code: mobile page has no artist colors.
- **Recommendation:** **Keep theme fetch on desktop.** No change.

---

## Summary table

| Area | Prefer | Reason |
|------|--------|--------|
| **Player (load + interact)** | **Mobile** | Lighter layout, already wired for mini/micro and play/tracklist. |
| **Metadata** | **Mobile** (same as player) | One less fetch; same DOM as player. Add desktop fallback only if we see failures. |
| **Login / wishlist / follow** | **Desktop** | Our selectors and flow are desktop-only; required for reliability. |
| **Album themes** | **Desktop** | Only desktop has artist theme (custom-design-rules-style / data-design). |

---

## How to test yourself

1. **Response size and DOM markers**  
   Run the research script (requires network):

   ```bash
   python "Bandcamp Player/bandcamp_desktop_vs_mobile_research.py"
   ```

   It fetches the same album URL with desktop and mobile UA and reports:
   - Response size for each
   - Presence of key strings (tralbum, follow-unfollow, collect-item, custom-design-rules-style, etc.) in the initial HTML.

2. **Player reliability**  
   - Leave the player on mobile UA and use the app normally; note any albums that fail to load or play.
   - Optionally change the player to desktop UA (in code: set the same UA on `web_view` as `_fan_desktop_ua`) and compare load time and behavior on a few albums.

3. **Metadata**  
   - If artist/album or cover art is missing for some albums, open DevTools on the album page and check whether `.tralbum-name`, `.tralbum-artist`, and `#tralbum-art-carousel` exist in the mobile DOM. If not, consider desktop fallback for metadata for that URL.

---

## Possible future tweaks

- **Setting: “Use desktop site for player”**  
  If we ever want to A/B test, we could add a setting that switches the **player** profile (and only the player) to desktop UA, leaving fan profile and theme fetch as they are.

- **Metadata from desktop when missing on mobile**  
  If we detect empty metadata after extracting from the mobile page, we could trigger a one-off desktop fetch (like theme) and parse artist/album/cover from that HTML.
