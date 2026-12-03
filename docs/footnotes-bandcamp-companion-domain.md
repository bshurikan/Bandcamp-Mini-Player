# Footnotes / `ftnts.com` main-frame navigation (external browser)

## Symptom

Some Bandcamp album URLs (notably **Footnotes** releases on `ftnts.bandcamp.com`) appeared to **open in the system default browser** instead of staying in the app’s embedded WebEngine view. The in-app page could fail to finish loading (`loadFinished` not firing), the loading overlay could fall back, and the track list could look wrong or stale if navigation was aborted mid-load.

Example album URL (slug may change over time as the label updates the release):

- `https://ftnts.bandcamp.com/album/milestones-act-i-ii-3`

## Root cause

The main player uses `BandcampOnlyWebEnginePage`, which only allows **main-frame** navigations to URLs the app considers in-policy. Historically that was implemented as a **substring** check: the URL string had to contain `bandcamp.com` or `bcbits.com`.

Footnotes link their Bandcamp presence to their own site **`ftnts.com`** (see the label sidebar on Bandcamp). Bandcamp’s page JavaScript (including fraud/checkout-related code) can perform a **top-level navigation** to `https://ftnts.com/...`. That URL does **not** contain `bandcamp.com`, so the page policy treated it as external, called `webbrowser.open()`, and **rejected** the navigation inside the webview.

Separately, the resource interceptor only treated **Bandcamp / bcbits** request hosts as first-party. If the document were ever on `ftnts.com`, subresources on that host would have been blocked as third-party, breaking the page even if navigation were allowed.

## Hypothesis: URL updates and redirects

It is plausible that **the album URL changed after you added it to a playlist** (e.g. Footnotes merged “Act I” and “Act II” into one preorder, or changed the slug). In that situation:

- **HTTP redirects between `*.bandcamp.com` URLs** (old slug → new slug) still stay on a Bandcamp host; by themselves they do not trigger “open in external browser” under the old substring rule.
- What **does** trigger the old bug is any **main-frame** target whose host is **not** Bandcamp/bcbits—most relevant here **`ftnts.com`**—regardless of whether your playlist row still points at an older or newer `ftnts.bandcamp.com` path.

So a combination is possible: **playlist URL / canonical slug drift** (confusing logs or “wrong” album context) **plus** a **navigation to `ftnts.com`** (the actual external-browser trigger).

## Fix (implemented)

Policy is **host-based** and centralized in `modules/utils.py`:

- **`BANDCAMP_COMPANION_PAGE_HOSTS`** — label storefront / marketing hosts Bandcamp may navigate to. Currently includes **`ftnts.com`** for Footnotes.
- **`is_allowed_webview_main_frame_url()`** — used by `BandcampOnlyWebEnginePage` and `load_url()` in `modules/player_window.py` for allowed main-frame targets (`http`/`https` only; host must be `*.bandcamp.com`, `*.bcbits.com`, or a listed companion).
- **`is_bandcamp_first_party_request_url()`** — used by `modules/interceptor.py` via `_is_first_party()` so requests to companion hosts are not blocked as third-party when that page is shown.

Adding another label later: extend **`BANDCAMP_COMPANION_PAGE_HOSTS`** in `utils.py` only (navigation and interceptor stay aligned).

## Security note

The old substring check accidentally allowed malicious URLs such as `https://evil.example/?x=https://bandcamp.com/...` because `bandcamp.com` appeared in the query string. The new logic uses the **request URL’s host** only, which closes that hole.

## Related docs

- `docs/SECURITY.md` — high-level description of main-frame restrictions (may still mention the legacy substring behavior until updated).
- `docs/RESOURCE_BLOCKING.md` — interceptor behavior and first-party rules.
