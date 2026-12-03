"""Main-process hooks: stop local IV canvas paint and mirror state to subprocess."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, QTimer, QObject, Signal, QRunnable, QThreadPool
from PySide6.QtGui import QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QLabel

from modules.utils import prefer_bandcamp_bcbits_album_art_high_res_url, HQ_ALBUM_VIEWER_MAX_PIXEL_DIM

logger = logging.getLogger("bandcamp.iv_canvas")

# IV encode cap — aligned with HQ album disk cache (image viewer + lightboxes only).
_IV_HQ_COVER_MAX_PIXEL_DIM = HQ_ALBUM_VIEWER_MAX_PIXEL_DIM


def _clear_label_visible_pixmap(image_label) -> None:
    """Clear on-screen cover without wiping ZoomableImageViewer._original_pixmap (IPC source)."""
    if image_label is None:
        return
    orig_pm = getattr(image_label, "_original_pixmap", None)
    try:
        QLabel.setPixmap(image_label, QPixmap())
    except Exception:
        try:
            image_label.setPixmap(QPixmap())
            orig_pm = getattr(image_label, "_original_pixmap", None) or orig_pm
        except Exception:
            pass
    if orig_pm is not None and not orig_pm.isNull():
        image_label._original_pixmap = orig_pm


def _iv_target_page_url(parent_window) -> str:
    if parent_window is None:
        return ""
    page = getattr(parent_window, "_iv_navigation_target_url", None) or ""
    if not page:
        page = getattr(parent_window, "_url_we_are_loading", None) or ""
    if not page:
        page = getattr(parent_window, "_current_cover_art_page_url", None) or ""
    return _norm_iv_page_url(page)


def _mobile_cover_pixmap_for_iv(parent_window) -> Optional[QPixmap]:
    """Fast mobile-tier art from cache or synchronous disk load for the target page."""
    if parent_window is None:
        return None
    url = getattr(parent_window, "_current_cover_art_url", None)
    cache = getattr(parent_window, "_cover_art_cache", None)
    if url and cache:
        page_url = _norm_iv_page_url(
            getattr(parent_window, "_current_cover_art_page_url", None) or ""
        )
        target = _iv_target_page_url(parent_window)
        if not target or (page_url and page_url == target):
            pm = cache.get(url)
            if pm is not None and not pm.isNull():
                return pm
    page = _iv_target_page_url(parent_window)
    if not page:
        return None
    token_fn = getattr(parent_window, "_trusted_cover_art_token_for_page_url", None)
    load_fn = getattr(parent_window, "_load_cover_pixmap_from_disk", None)
    if not callable(token_fn) or not callable(load_fn):
        return None
    try:
        token = token_fn(page)
        if not token:
            return None
        pm = load_fn(page, expected_art_token=token)
        if pm is None or pm.isNull():
            return None
        if cache is not None and url:
            cache[url] = pm
        return pm
    except Exception:
        return None


def _iv_album_cover_page_ready(parent_window) -> bool:
    """True when album cover state matches the page we are loading or showing."""
    if parent_window is None:
        return False
    pending = getattr(parent_window, "_iv_navigation_target_url", None)
    if not pending:
        return True
    pending_n = _norm_iv_page_url(pending)
    page_n = _norm_iv_page_url(
        getattr(parent_window, "_current_cover_art_page_url", None) or ""
    )
    if page_n and page_n == pending_n:
        return True
    loading_n = _norm_iv_page_url(
        getattr(parent_window, "_url_we_are_loading", None) or ""
    )
    if page_n and loading_n and page_n == loading_n:
        return True
    wv = getattr(parent_window, "web_view", None)
    if wv is not None:
        try:
            cur = _norm_iv_page_url(wv.url().toString())
            if cur and cur == pending_n:
                return True
            if page_n and cur and cur == page_n:
                return True
        except Exception:
            pass
    token_fn = getattr(parent_window, "_trusted_cover_art_token_for_page_url", None)
    if callable(token_fn):
        try:
            pending_tok = (token_fn(pending) or token_fn(pending_n) or "").strip()
            page_tok = (token_fn(page_n) or "").strip() if page_n else ""
            loading_tok = (token_fn(loading_n) or "").strip() if loading_n else ""
            if pending_tok and page_tok and pending_tok == page_tok:
                return True
            if pending_tok and loading_tok and pending_tok == loading_tok:
                return True
        except Exception:
            pass
    return False


def _iv_skip_redundant_album_mobile_push(
    host,
    parent_window,
    dialog,
    push_key: tuple[int, int, bool, int, str],
    *,
    force_hq: bool,
    force_artist_hq: bool,
    showing_artist: bool,
) -> bool:
    """Skip mobile IPC that would downgrade after HQ is on-canvas or already queued."""
    if force_hq or force_artist_hq or showing_artist:
        return False
    scope = str(push_key[4]) if len(push_key) > 4 else ""
    if not scope.startswith("album:mobile:"):
        return False
    if _iv_last_push_is_album_hq_for_current(host, parent_window, dialog):
        return True
    if not getattr(host, "_iv_pending_hq_cover_after_load", False):
        return False
    last = getattr(host, "_last_cover_push_key", None)
    if not last or len(last) < 5:
        return False
    return str(last[4]) == scope


def _iv_push_art_scope(
    parent_window,
    dialog,
    *,
    showing_artist: bool,
    force_hq: bool = False,
    force_artist_hq: bool = False,
) -> str:
    if showing_artist or force_artist_hq:
        key = (
            getattr(parent_window, "_image_viewer_artist_bio_cache_key", None)
            or getattr(parent_window, "_prefetched_artist_bio_image_cache_key", None)
            or ""
        )
        key = (key or "").strip()
        tier = "hq" if force_artist_hq else "mobile"
        return f"artist:{tier}:{key or 'unknown'}"
    raw_page = (
        getattr(parent_window, "_iv_navigation_target_url", None)
        or getattr(parent_window, "_current_cover_art_page_url", None)
        or getattr(parent_window, "_url_we_are_loading", None)
        or ""
    )
    token = ""
    token_fn = getattr(parent_window, "_trusted_cover_art_token_for_page_url", None)
    if raw_page and callable(token_fn):
        try:
            token = (token_fn(raw_page) or "").strip()
        except Exception:
            token = ""
    tier = "hq" if force_hq else "mobile"
    if token:
        return f"album:{tier}:{token}"
    page = _iv_target_page_url(parent_window)
    if page:
        return f"album:{tier}:page:{page}"
    return f"album:{tier}:unknown"


def _iv_album_hq_tier_available(parent_window) -> bool:
    """True when current mobile cover URL has a distinct larger bcbits tier to fetch."""
    if parent_window is None:
        return False
    url = (getattr(parent_window, "_current_cover_art_url", None) or "").strip()
    if not url:
        return False
    hq_url = prefer_bandcamp_bcbits_album_art_high_res_url(url)
    return bool(hq_url and hq_url.strip() and hq_url.strip() != url)


def _album_hq_pixmap_for_iv(parent_window) -> Optional[QPixmap]:
    if parent_window is None or not _iv_album_cover_page_ready(parent_window):
        return None
    fn = getattr(parent_window, "hq_album_pixmap_for_image_viewer", None)
    if not callable(fn):
        fn = getattr(parent_window, "cover_pixmap_for_image_viewer", None)
    if not callable(fn):
        return None
    try:
        pm = fn()
        if pm is not None and not pm.isNull():
            return pm
    except Exception:
        pass
    return None


def _hq_pixmap_larger_than_mobile(
    mobile_pm: Optional[QPixmap], hq_pm: Optional[QPixmap]
) -> bool:
    if (
        mobile_pm is None
        or hq_pm is None
        or mobile_pm.isNull()
        or hq_pm.isNull()
    ):
        return False
    try:
        return int(mobile_pm.cacheKey()) != int(hq_pm.cacheKey()) and (
            hq_pm.width() > mobile_pm.width() or hq_pm.height() > mobile_pm.height()
        )
    except Exception:
        return False


def _iv_cap_image_long_edge(img: QImage, max_dim: int) -> QImage:
    """Downscale for IV IPC encode (preserves aspect). No-op if already smaller."""
    if img.isNull() or max_dim <= 0:
        return img
    w, h = img.width(), img.height()
    if w <= max_dim and h <= max_dim:
        return img
    if w >= h:
        new_w = max_dim
        new_h = max(1, int(round(h * (max_dim / float(w)))))
    else:
        new_h = max_dim
        new_w = max(1, int(round(w * (max_dim / float(h)))))
    out = img.scaled(
        new_w,
        new_h,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return out if not out.isNull() else img


def _image_file_pixel_size(path: str) -> tuple[int, int]:
    try:
        reader = QImageReader(path)
        size = reader.size()
        if size.isValid() and size.width() > 0 and size.height() > 0:
            return int(size.width()), int(size.height())
    except Exception:
        pass
    return 0, 0


def _image_push_key(
    width: int,
    height: int,
    *,
    fit_contain: bool,
    art_scope: str,
    source_key: int = 0,
) -> tuple[int, int, bool, int, str]:
    return (
        int(width),
        int(height),
        bool(fit_contain),
        int(source_key),
        (art_scope or "unknown"),
    )


def _iv_cover_push_logical_key(
    push_key: tuple[int, int, bool, int, str] | None,
) -> tuple[int, int, bool, str] | None:
    """Subprocess dedup key — scope + dimensions (ignores pixmap/disk source_key)."""
    if not push_key or len(push_key) < 5:
        return None
    w, h, fc, _, scope = push_key
    return (int(w), int(h), bool(fc), str(scope or "unknown"))


def _iv_reset_cover_push_dedup(host) -> None:
    host._last_cover_push_key = None
    host._last_cover_delivered_logical_key = None
    host._cover_delivery_pending_logical = None


def _iv_cover_path_is_session_encoded(path: str, session_id: str) -> bool:
    """True for IV session encode cache files (safe to dedup before subprocess ack)."""
    if not path or not session_id:
        return False
    try:
        p = Path(path).resolve()
        sess = _session_dir(session_id).resolve()
        return p == sess or sess in p.parents
    except Exception:
        return False


def _iv_disk_bypass_safe_for_scope(parent_window, art_scope: str) -> bool:
    """HQ album cache can race with async disk writes — prefer in-memory HQ when ready."""
    if not art_scope.startswith("album:hq:"):
        return True
    fn = getattr(parent_window, "_hq_cover_memory_valid_for_current", None)
    if not callable(fn):
        return True
    try:
        return not bool(fn())
    except Exception:
        return True


def _iv_clear_album_hq_pending(host) -> None:
    if host is None:
        return
    host._iv_pending_hq_cover_after_load = False
    host._iv_hq_flush_attempts = 0
    host._iv_hq_flush_defer_log_count = 0


def _maybe_clear_album_hq_pending_for_scope(
    host, scope: str, parent_window, dialog
) -> None:
    if host is None or parent_window is None or dialog is None:
        return
    try:
        if str(scope or "") == _iv_album_hq_push_scope(parent_window, dialog):
            _iv_clear_album_hq_pending(host)
    except Exception:
        pass


def handle_iv_subprocess_cover_load_result(
    host,
    parent_window,
    ok: bool,
    path: str,
) -> None:
    """Confirm or roll back cover dedup after subprocess async decode."""
    if host is None:
        return
    pending = getattr(host, "_cover_delivery_pending_logical", None)
    if not ok:
        if pending is not None:
            logger.debug(
                "IV canvas: subprocess cover decode failed — retry via memory encode path=%r",
                (path or "")[:80],
            )
            host._cover_delivery_pending_logical = None
            host._last_cover_delivered_logical_key = None
            host._last_cover_push_key = None
            dlg = getattr(host, "_dialog", None)
            if parent_window is not None and dlg is not None and host.active:
                host._iv_pending_hq_cover_after_load = True
                attempts = int(getattr(host, "_iv_hq_flush_attempts", 0) or 0) + 1
                host._iv_hq_flush_attempts = attempts
                if attempts <= 8:
                    _schedule_iv_hq_cover_flush(parent_window, dlg, delay_ms=min(150 * attempts, 1200))
        return
    if pending is not None:
        host._last_cover_delivered_logical_key = pending
        host._cover_delivery_pending_logical = None
    dlg = getattr(host, "_dialog", None)
    if (
        parent_window is not None
        and dlg is not None
        and not bool(getattr(dlg, "_image_viewer_showing_artist", False))
    ):
        scope = ""
        if pending is not None and len(pending) >= 4:
            scope = str(pending[3])
        elif path:
            try:
                scope = _iv_album_hq_push_scope(parent_window, dlg)
            except Exception:
                scope = ""
        _maybe_clear_album_hq_pending_for_scope(host, scope, parent_window, dlg)
    # If entry chrome is still held (e.g. presented raced before delivery ack), reveal now.
    if dlg is not None and getattr(dlg, "_iv_entry_chrome_held", False):
        try:
            handle_iv_subprocess_canvas_presented(host, parent_window)
        except Exception:
            pass


def handle_iv_subprocess_canvas_presented(host, parent_window) -> None:
    """Reveal held chrome only after the canvas window is visible with cover."""
    if host is None:
        return
    dlg = getattr(host, "_dialog", None)
    if dlg is None or not getattr(dlg, "_iv_entry_chrome_held", False):
        return
    if not _iv_offload_cover_push_allowed(host, dlg):
        return
    if _iv_should_defer_entry_chrome_reveal_for_hq(host, parent_window, dlg):
        logger.debug("IV canvas: defer chrome reveal until HQ cover presents")
        # Still map canvas so mobile art is visible while HQ encodes.
        try:
            if hasattr(host, "send_canvas_show"):
                host.send_canvas_show()
        except Exception:
            pass
        return
    try:
        reveal_iv_chrome_with_canvas(dlg, parent_window)
    except Exception:
        pass


def _iv_should_defer_entry_chrome_reveal_for_hq(host, parent_window, dialog) -> bool:
    """True only when mobile art presented and an HQ upgrade is still pending.

    Do not defer for HQ-first opens: presented can arrive before cover_load_result,
    and treating "HQ not yet delivered" as defer left chrome stuck until the 2.5s failsafe.
    """
    if host is None or parent_window is None or dialog is None:
        return False
    if bool(getattr(dialog, "_image_viewer_showing_artist", False)):
        return False
    if not getattr(host, "_iv_pending_hq_cover_after_load", False):
        return False
    if not _iv_album_hq_upgrade_available(parent_window):
        return False
    last = getattr(host, "_last_cover_push_key", None)
    if not isinstance(last, tuple) or len(last) < 5:
        return False
    return str(last[4] or "").startswith("album:mobile:")


def _iv_cover_logical_already_delivered(
    host, push_key: tuple[int, int, bool, int, str]
) -> bool:
    logical = _iv_cover_push_logical_key(push_key)
    if logical is None:
        return False
    return getattr(host, "_last_cover_delivered_logical_key", None) == logical


def _iv_cover_delivery_in_flight(
    host, push_key: tuple[int, int, bool, int, str]
) -> bool:
    logical = _iv_cover_push_logical_key(push_key)
    if logical is None:
        return False
    return getattr(host, "_cover_delivery_pending_logical", None) == logical


def _disk_file_push_key(
    path: str,
    width: int,
    height: int,
    fit_contain: bool,
    art_scope: str,
) -> tuple[int, int, bool, int, str]:
    try:
        st = os.stat(path)
        source_key = int(st.st_mtime_ns ^ (st.st_size << 1)) & 0xFFFFFFFF
    except Exception:
        source_key = int(hashlib.md5(path.encode("utf-8")).hexdigest()[:8], 16)
    return _image_push_key(
        width,
        height,
        fit_contain=fit_contain,
        art_scope=art_scope,
        source_key=source_key,
    )


def _iv_album_mobile_disk_path(parent_window) -> Optional[str]:
    page = _iv_target_page_url(parent_window)
    if not page:
        return None
    token_fn = getattr(parent_window, "_trusted_cover_art_token_for_page_url", None)
    hash_fn = getattr(parent_window, "_album_url_hash", None)
    cache_dir_fn = getattr(parent_window, "_cover_art_cache_dir", None)
    read_token_fn = getattr(parent_window, "_read_cover_art_disk_token", None)
    if not callable(token_fn) or not callable(hash_fn) or not callable(cache_dir_fn):
        return None
    token = (token_fn(page) or "").strip()
    if not token:
        return None
    if callable(read_token_fn):
        stored = (read_token_fn(page) or "").strip()
        if stored and stored != token:
            return None
    page_hash = hash_fn(page)
    cache_dir = cache_dir_fn()
    if not page_hash or not cache_dir:
        return None
    for ext in (".jpg", ".png"):
        cover_path = cache_dir / f"{page_hash}{ext}"
        if cover_path.is_file():
            return str(cover_path)
    return None


def _iv_album_hq_disk_path(parent_window) -> Optional[str]:
    if parent_window is None or not _iv_album_cover_page_ready(parent_window):
        return None
    settings = getattr(parent_window, "settings", {}) or {}
    if not settings.get("bandcamp_hq_art_in_viewer_and_lightboxes", True):
        return None
    mobile_url = getattr(parent_window, "_current_cover_art_url", None)
    if not mobile_url:
        return None
    hq_url = prefer_bandcamp_bcbits_album_art_high_res_url(mobile_url)
    if not hq_url:
        return None
    path_fn = getattr(parent_window, "_hq_album_disk_path_for_load", None)
    if not callable(path_fn):
        return None
    path = path_fn(hq_url)
    return str(path) if path else None


def _iv_artist_disk_path(parent_window, tier: str, cache_key: str) -> Optional[str]:
    key = (cache_key or "").strip()
    if not key or key == "unknown":
        resolve_fn = getattr(parent_window, "_resolve_image_viewer_artist_cache_key", None)
        if callable(resolve_fn):
            key = (resolve_fn() or "").strip()
    if not key:
        return None
    if tier == "mobile":
        path_fn = getattr(parent_window, "_artist_bio_thumb_disk_path", None)
    elif tier == "hq":
        path_fn = getattr(parent_window, "_artist_bio_hq_disk_path", None)
    else:
        return None
    if not callable(path_fn):
        return None
    path = path_fn(key)
    return str(path) if path else None


def _iv_cover_disk_path_for_scope(parent_window, art_scope: str) -> Optional[str]:
    parts = (art_scope or "").split(":", 2)
    if len(parts) < 2:
        return None
    kind, tier = parts[0], parts[1]
    if kind == "album":
        if tier == "mobile":
            return _iv_album_mobile_disk_path(parent_window)
        if tier == "hq":
            return _iv_album_hq_disk_path(parent_window)
    elif kind == "artist":
        cache_key = parts[2] if len(parts) > 2 else ""
        return _iv_artist_disk_path(parent_window, tier, cache_key)
    return None


def _iv_album_hq_push_scope(parent_window, dialog) -> str:
    return _iv_push_art_scope(
        parent_window, dialog, showing_artist=False, force_hq=True
    )


def _iv_last_push_is_album_hq_for_current(
    host, parent_window, dialog
) -> bool:
    last = getattr(host, "_last_cover_push_key", None)
    if not last or len(last) < 5:
        return False
    return str(last[4]) == _iv_album_hq_push_scope(parent_window, dialog)


def _iv_album_hq_upgrade_available(parent_window) -> bool:
    if not _iv_album_cover_page_ready(parent_window):
        return False
    mobile_pm = _mobile_cover_pixmap_for_iv(parent_window)
    hq_pm = _album_hq_pixmap_for_iv(parent_window)
    return _hq_pixmap_larger_than_mobile(mobile_pm, hq_pm)


def _ensure_iv_album_hq_upgrade_scheduled(
    parent_window, dialog, host
) -> None:
    if not _iv_album_hq_upgrade_available(parent_window):
        return
    host._iv_pending_hq_cover_after_load = True
    _schedule_iv_hq_cover_flush(parent_window, dialog)


def _artist_mobile_pixmap_for_iv(parent_window, dialog) -> Optional[QPixmap]:
    """Artist thumb / prefetch only — never HQ disk (lazy upgrade is separate)."""
    if parent_window is None:
        return None
    key = (
        getattr(parent_window, "_image_viewer_artist_bio_cache_key", None)
        or getattr(parent_window, "_prefetched_artist_bio_image_cache_key", None)
        or ""
    )
    key = (key or "").strip()
    thumb_fn = getattr(parent_window, "_artist_bio_thumb_disk_path", None)
    if key and callable(thumb_fn):
        try:
            thumb_path = thumb_fn(key)
            if thumb_path is not None:
                pm = QPixmap(str(thumb_path))
                if not pm.isNull():
                    return pm
        except Exception:
            pass
    thumb_only_fn = getattr(parent_window, "artist_thumb_pixmap_for_image_viewer", None)
    if callable(thumb_only_fn):
        try:
            pm = thumb_only_fn(key or None)
            if pm is not None and not pm.isNull():
                return pm
        except Exception:
            pass
    if dialog is not None:
        pm = getattr(dialog, "_artist_bio_pixmap", None)
        if pm is not None and not pm.isNull():
            return pm
    pf = getattr(parent_window, "_prefetched_artist_bio_pixmap", None)
    if pf is not None and not pf.isNull():
        return pf
    return None


def _stash_iv_album_hq(dialog, image_label, hq_pm: QPixmap) -> None:
    if hq_pm is None or hq_pm.isNull():
        return
    try:
        dialog._cover_art_pixmap = hq_pm
    except Exception:
        pass
    if image_label is not None:
        try:
            image_label._original_pixmap = hq_pm
        except Exception:
            pass


def _norm_iv_page_url(url: str) -> str:
    u = (url or "").strip().rstrip("/").split("?")[0].split("#")[0]
    return u.replace("http://", "https://").lower() if u.startswith("http") else u.lower()


def _iv_dialog_art_matches_page(dialog, parent_window) -> bool:
    """True when IV dialog cover/artist state belongs to the page being loaded or shown."""
    if dialog is None or parent_window is None:
        return True
    target = _norm_iv_page_url(getattr(parent_window, "_url_we_are_loading", None) or "")
    if not target:
        target = _norm_iv_page_url(getattr(parent_window, "_current_cover_art_page_url", None) or "")
    if not target and getattr(parent_window, "web_view", None) and parent_window.web_view:
        try:
            target = _norm_iv_page_url(parent_window.web_view.url().toString())
        except Exception:
            target = ""
    if not target:
        return True
    dlg_page = _norm_iv_page_url(getattr(dialog, "_iv_source_page_url", None) or "")
    loading = bool(
        getattr(parent_window, "_url_we_are_loading", None)
        or getattr(parent_window, "is_loading", False)
    )
    if not dlg_page:
        # After navigation reset _iv_source_page_url is cleared; don't trust dialog pixmaps mid-load.
        return not loading
    return dlg_page == target


def _resolve_iv_cover_pixmap(
    dialog,
    image_label,
    parent_window=None,
    *,
    prefer_mobile: bool = False,
    force_hq: bool = False,
    force_artist_hq: bool = False,
) -> Optional[QPixmap]:
    """Pixmap to mirror to the canvas subprocess (page-trusted sources only)."""
    pw = parent_window or getattr(dialog, "_image_viewer_parent_window", None)
    art_ok = _iv_dialog_art_matches_page(dialog, pw)
    showing_artist = bool(getattr(dialog, "_image_viewer_showing_artist", False))

    if showing_artist:
        if force_artist_hq:
            fn = getattr(pw, "artist_pixmap_for_image_viewer", None) if pw else None
            if callable(fn):
                try:
                    key = getattr(pw, "_image_viewer_artist_bio_cache_key", None)
                    pm = fn(key or None)
                    if pm is not None and not pm.isNull():
                        return pm
                except Exception:
                    pass
        pm = _artist_mobile_pixmap_for_iv(pw, dialog)
        if pm is not None and not pm.isNull():
            return pm
        if art_ok:
            pm = getattr(dialog, "_artist_bio_pixmap", None)
            if pm is not None and not pm.isNull():
                return pm
        return None

    if force_hq:
        pm = _album_hq_pixmap_for_iv(pw)
        if pm is not None and not pm.isNull():
            return pm

    if prefer_mobile or _main_window_url_loading(pw) or not force_hq:
        mobile_pm = _mobile_cover_pixmap_for_iv(pw)
        if mobile_pm is not None and not mobile_pm.isNull():
            return mobile_pm

    if art_ok:
        pm = getattr(dialog, "_cover_art_pixmap", None)
        if pm is not None and not pm.isNull():
            return pm
        pm = getattr(image_label, "_original_pixmap", None) if image_label is not None else None
        if pm is not None and not pm.isNull():
            return pm

    return _mobile_cover_pixmap_for_iv(pw)


def _main_window_url_loading(parent_window) -> bool:
    if parent_window is None:
        return False
    return bool(
        getattr(parent_window, "is_loading", False)
        or getattr(parent_window, "_url_we_are_loading", None)
    )


class _IvCoverPushBridge(QObject):
    """Marshals IV cover JPEG/PNG encode from QThreadPool back to the GUI thread."""

    finished = Signal(int, str, bool, object)  # seq, path, fit_contain, push_key
    failed = Signal(int)  # seq


class _IvCoverPushRunnable(QRunnable):
    """Save cover QImage to disk off the GUI thread (avoids blocking WebEngine during URL load)."""

    def __init__(
        self,
        bridge: _IvCoverPushBridge,
        seq: int,
        image: QImage,
        path: str,
        *,
        fit_contain: bool,
        push_key: tuple[int, int, bool, int],
        jpeg: bool,
        jpeg_quality: int = 92,
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._seq = seq
        self._image = QImage(image)
        self._path = path
        self._fit_contain = fit_contain
        self._push_key = push_key
        self._jpeg = jpeg
        self._jpeg_quality = jpeg_quality

    def run(self) -> None:
        try:
            if self._jpeg:
                ok = self._image.save(self._path, "JPEG", self._jpeg_quality)
            else:
                ok = self._image.save(self._path, "PNG")
            if ok:
                self._bridge.finished.emit(
                    self._seq, self._path, self._fit_contain, self._push_key
                )
            else:
                self._bridge.failed.emit(self._seq)
        except Exception:
            try:
                self._bridge.failed.emit(self._seq)
            except Exception:
                pass


def _ensure_cover_push_worker(host) -> _IvCoverPushBridge:
    bridge = getattr(host, "_cover_push_bridge", None)
    if bridge is not None:
        return bridge
    bridge = _IvCoverPushBridge(host)
    host._cover_push_bridge = bridge
    host._cover_push_seq = 0
    host._cover_push_inflight_seq = 0
    host._cover_push_deferred = False
    bridge.finished.connect(
        lambda seq, path, fc, pk: _on_iv_cover_push_finished(host, seq, path, fc, pk)
    )
    bridge.failed.connect(lambda seq: _on_iv_cover_push_failed(host, seq))
    return bridge


def _next_cover_push_seq(host) -> int:
    seq = int(getattr(host, "_cover_push_seq", 0) or 0) + 1
    host._cover_push_seq = seq
    host._cover_push_inflight_seq = seq
    return seq


def _invalidate_cover_push_inflight(host) -> None:
    """Drop stale async encodes when a cache-hit or newer toggle wins."""
    seq = int(getattr(host, "_cover_push_seq", 0) or 0) + 1
    host._cover_push_seq = seq
    host._cover_push_inflight_seq = 0


def _cancel_iv_hq_flush_timers(host) -> None:
    if host is None:
        return
    for attr in ("_iv_hq_cover_flush_timer", "_iv_hq_artist_flush_timer"):
        timer = getattr(host, attr, None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass


def _iv_hq_flush_allowed(parent_window, dialog, host) -> bool:
    if parent_window is None or host is None:
        return False
    if getattr(dialog, "_iv_closing", False):
        return False
    if _main_window_url_loading(parent_window):
        return bool(getattr(host, "_iv_early_url_loading_dismissed", False))
    return True


def _iv_hq_flush_loading_detail(parent_window, host) -> str:
    early = bool(getattr(host, "_iv_early_url_loading_dismissed", False))
    is_loading = bool(getattr(parent_window, "is_loading", False))
    uw = getattr(parent_window, "_url_we_are_loading", None)
    if uw is not None and hasattr(uw, "toString"):
        uw = (uw.toString() or "").strip()
    else:
        uw = str(uw or "").strip()
    return (
        f"is_loading={is_loading} url_we_are_loading={bool(uw)} "
        f"early_dismissed={early}"
    )


def _iv_hq_flush_page_wait_detail(parent_window) -> str:
    pending = _norm_iv_page_url(
        getattr(parent_window, "_iv_navigation_target_url", None) or ""
    )
    page = _norm_iv_page_url(
        getattr(parent_window, "_current_cover_art_page_url", None) or ""
    )
    loading_uw = getattr(parent_window, "_url_we_are_loading", None)
    if loading_uw is not None and hasattr(loading_uw, "toString"):
        loading_uw = (loading_uw.toString() or "").strip()
    else:
        loading_uw = str(loading_uw or "").strip()
    loading = _norm_iv_page_url(loading_uw)
    wv = ""
    wv_obj = getattr(parent_window, "web_view", None)
    if wv_obj is not None:
        try:
            wv = _norm_iv_page_url(wv_obj.url().toString())
        except Exception:
            wv = ""
    return (
        f"nav_target={pending or 'none'} page={page or 'none'} "
        f"loading={loading or 'none'} webview={wv or 'none'}"
    )


def _iv_hq_flush_should_log_retry(attempts: int) -> bool:
    return attempts <= 1 or attempts % 10 == 0 or attempts >= 118


def _iv_hq_flush_log_defer(
    host,
    reason: str,
    parent_window,
    *,
    extra: str = "",
) -> None:
    if host is None:
        return
    n = int(getattr(host, "_iv_hq_flush_defer_log_count", 0) or 0) + 1
    host._iv_hq_flush_defer_log_count = n
    if _iv_hq_flush_should_log_retry(n):
        _log_iv_hq_flush(
            reason,
            parent_window=parent_window,
            host=host,
            attempts=n,
            extra=extra,
        )


def _log_iv_hq_flush(
    reason: str,
    *,
    parent_window=None,
    host=None,
    attempts: Optional[int] = None,
    delay_ms: Optional[int] = None,
    extra: str = "",
) -> None:
    parts = [f"[IV HQ flush] {reason}"]
    if attempts is not None:
        parts.append(f"attempt={attempts}")
    if delay_ms is not None:
        parts.append(f"delay_ms={delay_ms}")
    if parent_window is not None:
        scope = ""
        try:
            dlg = getattr(parent_window, "_image_viewer_dialog", None)
            if dlg is not None:
                scope = _iv_album_hq_push_scope(parent_window, dlg)
        except Exception:
            pass
        if scope:
            parts.append(f"scope={scope}")
    if host is not None and getattr(host, "_iv_pending_hq_cover_after_load", False):
        parts.append("pending=True")
    if extra:
        parts.append(extra)
    logger.debug(" ".join(parts))


def _schedule_iv_hq_cover_flush(
    parent_window, dialog=None, *, delay_ms: Optional[int] = None
) -> None:
    if parent_window is None:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    host = getattr(parent_window, "_iv_canvas_host", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        _log_iv_hq_flush(
            "schedule skipped (offload push not allowed)",
            parent_window=parent_window,
            host=host,
            delay_ms=delay_ms,
        )
        return
    if bool(getattr(dlg, "_image_viewer_showing_artist", False)):
        # Album HQ may finish while artist view is active; apply on return to album.
        host._iv_pending_hq_cover_after_load = True
        _log_iv_hq_flush(
            "schedule deferred (artist view active)",
            parent_window=parent_window,
            host=host,
            delay_ms=delay_ms,
        )
        return
    host._iv_pending_hq_cover_after_load = True
    valid_fn = getattr(parent_window, "_hq_cover_memory_valid_for_current", None)
    if callable(valid_fn):
        try:
            if valid_fn() and (delay_ms is None or delay_ms == 0):
                host._iv_hq_flush_attempts = 0
        except Exception:
            pass
    timer = getattr(host, "_iv_hq_cover_flush_timer", None)
    if timer is None:
        timer = QTimer(host)
        timer.setSingleShot(True)

        def _fire(pw=parent_window, d=dlg):
            _flush_pending_iv_hq_cover_push(pw, d)

        timer.timeout.connect(_fire)
        host._iv_hq_cover_flush_timer = timer
    if delay_ms is None:
        delay_ms = 0 if _iv_hq_flush_allowed(parent_window, dlg, host) else 150
    if timer.isActive() and delay_ms == 0:
        _log_iv_hq_flush(
            "schedule coalesced (timer active; immediate flush skipped)",
            parent_window=parent_window,
            host=host,
            delay_ms=0,
            extra=_iv_hq_flush_loading_detail(parent_window, host),
        )
        return
    try:
        timer.stop()
    except Exception:
        pass
    timer.start(max(0, int(delay_ms)))
    if int(delay_ms) == 0:
        _log_iv_hq_flush(
            "scheduled (immediate)",
            parent_window=parent_window,
            host=host,
            delay_ms=0,
            extra=_iv_hq_flush_loading_detail(parent_window, host),
        )


def _schedule_iv_hq_artist_flush(parent_window, dialog=None) -> None:
    if parent_window is None:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    host = getattr(parent_window, "_iv_canvas_host", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        return
    if not bool(getattr(dlg, "_image_viewer_showing_artist", False)):
        return
    host._iv_pending_hq_artist_push = True
    timer = getattr(host, "_iv_hq_artist_flush_timer", None)
    if timer is None:
        timer = QTimer(host)
        timer.setSingleShot(True)

        def _fire(pw=parent_window, d=dlg):
            _flush_pending_iv_hq_artist_push(pw, d)

        timer.timeout.connect(_fire)
        host._iv_hq_artist_flush_timer = timer
    delay_ms = 0 if _iv_hq_flush_allowed(parent_window, dlg, host) else 150
    try:
        timer.stop()
    except Exception:
        pass
    timer.start(delay_ms)


def invalidate_iv_canvas_cover_push_for_view_change(
    parent_window, dialog=None
) -> None:
    """Drop stale cover IPC when toggling album/artist in IV (cancel opposite HQ tier)."""
    host = getattr(parent_window, "_iv_canvas_host", None)
    if host is None:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    _invalidate_cover_push_inflight(host)
    _iv_reset_cover_push_dedup(host)
    host._cover_push_desired_key = None
    host._pending_cover_push = None
    host._cover_push_deferred = False
    showing_artist = bool(getattr(dlg, "_image_viewer_showing_artist", False))
    if showing_artist:
        timer = getattr(host, "_iv_hq_cover_flush_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
    else:
        host._iv_pending_hq_artist_push = False
        timer = getattr(host, "_iv_hq_artist_flush_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass
        if getattr(host, "_iv_pending_hq_cover_after_load", False):
            _schedule_iv_hq_cover_flush(parent_window, dlg)


def invalidate_iv_canvas_cover_cache_for_navigation(parent_window) -> None:
    """Drop in-flight IV cover work when the main page URL changes.

    On-disk encodes are keyed by pixmap cacheKey, so they remain safe to reuse
    across navigations; only memory/in-flight state is reset here.
    Keep the subprocess cover visible until a trusted mobile push replaces it.
    """
    host = getattr(parent_window, "_iv_canvas_host", None)
    if host is None:
        return
    _invalidate_cover_push_inflight(host)
    had_pending_hq = bool(getattr(host, "_iv_pending_hq_cover_after_load", False))
    _cancel_iv_hq_flush_timers(host)
    _iv_reset_cover_push_dedup(host)
    host._cover_push_desired_key = None
    host._cover_push_file_cache = {}
    host._pending_cover_push = None
    host._cover_push_deferred = False
    if had_pending_hq:
        _log_iv_hq_flush(
            "navigation invalidate cancelled HQ timer (pending preserved)",
            parent_window=parent_window,
            host=host,
            extra=_iv_hq_flush_page_wait_detail(parent_window),
        )
    try:
        parent_window._iv_hq_ready_logged_scope = None
    except Exception:
        pass


def _on_iv_cover_push_finished(
    host,
    seq: int,
    path: str,
    fit_contain: bool,
    push_key: tuple[int, int, bool, int],
) -> None:
    if seq != int(getattr(host, "_cover_push_inflight_seq", 0) or 0):
        return
    if push_key != getattr(host, "_cover_push_desired_key", None):
        host._cover_push_inflight_seq = 0
        return
    host._cover_push_inflight_seq = 0
    dlg = getattr(host, "_dialog", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        return
    parent_window = getattr(host, "_parent_window", None)
    allow_during_load = bool(
        getattr(host, "_allow_cover_during_load_flush", False)
        or getattr(host, "_allow_cover_during_load_push", False)
    )
    host._allow_cover_during_load_push = False
    if _main_window_url_loading(parent_window) and not allow_during_load:
        host._cover_push_deferred = True
        host._pending_cover_push = (path, fit_contain, push_key)
        return
    if not host.active:
        return
    if not _iv_offload_cover_push_allowed(host, dlg):
        return
    host._pending_cover_push = None
    _cover_push_cache_put(host, push_key, path, fit_contain=fit_contain)
    _deliver_cover_push(host, path, fit_contain, push_key)


def _on_iv_cover_push_failed(host, seq: int) -> None:
    if seq != int(getattr(host, "_cover_push_inflight_seq", 0) or 0):
        return
    host._cover_push_inflight_seq = 0
    logger.debug("IV canvas: async cover encode failed (seq=%s)", seq)
    host._allow_cover_during_load_push = False
    dlg = getattr(host, "_dialog", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        return
    pw = getattr(host, "_parent_window", None)
    if dlg is not None and getattr(dlg, "_iv_entry_chrome_held", False):
        try:
            reveal_iv_chrome_with_canvas(dlg, pw)
        except Exception:
            pass
    if getattr(host, "_iv_url_load_finish_pending", False):
        if pw:
            _finalize_iv_url_load_finish(pw, host)


def _host_cover_work_pending(host) -> bool:
    return bool(
        int(getattr(host, "_cover_push_inflight_seq", 0) or 0) != 0
        or getattr(host, "_cover_push_deferred", False)
    )


def _iv_offload_cover_push_allowed(host, dialog=None) -> bool:
    """True when IV is open and the subprocess should accept cover IPC."""
    if host is None or not host.active:
        return False
    if getattr(host, "_warm_standby", False):
        return False
    dlg = dialog if dialog is not None else getattr(host, "_dialog", None)
    if dlg is None:
        return False
    if getattr(dlg, "_iv_closing", False):
        return False
    return bool(getattr(dlg, "_iv_canvas_offload_active", False))


def _flush_pending_iv_hq_cover_push(parent_window, dialog=None) -> None:
    """Lazy HQ subprocess push after mobile art is on the canvas (open or URL load)."""
    if parent_window is None:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    host = getattr(parent_window, "_iv_canvas_host", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        if host is not None:
            host._iv_pending_hq_cover_after_load = False
        _log_iv_hq_flush(
            "aborted (offload push not allowed; cleared pending)",
            parent_window=parent_window,
            host=host,
        )
        return
    if not getattr(host, "_iv_pending_hq_cover_after_load", False):
        return
    if bool(getattr(dlg, "_image_viewer_showing_artist", False)):
        _log_iv_hq_flush(
            "deferred (artist view active)",
            parent_window=parent_window,
            host=host,
        )
        return
    if not _iv_album_cover_page_ready(parent_window):
        _iv_hq_flush_log_defer(
            host,
            "retry (album cover page not ready)",
            parent_window,
            extra=_iv_hq_flush_page_wait_detail(parent_window),
        )
        _schedule_iv_hq_cover_flush(parent_window, dlg)
        return
    if not _iv_hq_flush_allowed(parent_window, dlg, host):
        _iv_hq_flush_log_defer(
            host,
            "retry (URL loading blocks flush)",
            parent_window,
            extra=_iv_hq_flush_loading_detail(parent_window, host),
        )
        _schedule_iv_hq_cover_flush(parent_window, dlg)
        return
    mobile_pm = _mobile_cover_pixmap_for_iv(parent_window)
    hq_pm = _album_hq_pixmap_for_iv(parent_window)
    if hq_pm is None or hq_pm.isNull():
        if not _iv_album_hq_tier_available(parent_window):
            _iv_clear_album_hq_pending(host)
            _log_iv_hq_flush(
                "aborted (no HQ tier for current mobile URL; cleared pending)",
                parent_window=parent_window,
                host=host,
            )
        else:
            attempts = int(getattr(host, "_iv_hq_flush_attempts", 0) or 0) + 1
            host._iv_hq_flush_attempts = attempts
            if attempts > 120:
                _iv_clear_album_hq_pending(host)
                _log_iv_hq_flush(
                    "aborted (HQ pixmap still null after max retries; cleared pending)",
                    parent_window=parent_window,
                    host=host,
                    attempts=attempts,
                    extra=_iv_hq_flush_page_wait_detail(parent_window),
                )
            else:
                if _iv_hq_flush_should_log_retry(attempts):
                    _log_iv_hq_flush(
                        "retry (HQ tier available but pixmap not ready)",
                        parent_window=parent_window,
                        host=host,
                        attempts=attempts,
                    )
                _schedule_iv_hq_cover_flush(
                    parent_window,
                    dlg,
                    delay_ms=min(50 * attempts, 500),
                )
        return
    if mobile_pm is not None and not _hq_pixmap_larger_than_mobile(mobile_pm, hq_pm):
        _iv_clear_album_hq_pending(host)
        _log_iv_hq_flush(
            "aborted (HQ not larger than mobile; cleared pending)",
            parent_window=parent_window,
            host=host,
            extra=(
                f"mobile={mobile_pm.width()}x{mobile_pm.height()} "
                f"hq={hq_pm.width()}x{hq_pm.height()}"
            ),
        )
        return
    if _iv_last_push_is_album_hq_for_current(host, parent_window, dlg):
        _iv_clear_album_hq_pending(host)
        _log_iv_hq_flush(
            "skipped (album HQ already on canvas)",
            parent_window=parent_window,
            host=host,
        )
        return
    bundle = getattr(dlg, "_iv_offload_bundle", None) or {}
    image_label = bundle.get("image_label")
    if image_label is None:
        image_label = getattr(parent_window, "_image_viewer_image_label", None)
    _log_iv_hq_flush(
        "pushing album HQ to subprocess",
        parent_window=parent_window,
        host=host,
        extra=(
            f"mobile={mobile_pm.width() if mobile_pm else 0}x"
            f"{mobile_pm.height() if mobile_pm else 0} "
            f"hq={hq_pm.width()}x{hq_pm.height()}"
        ),
    )
    push_cover_image(
        parent_window,
        dlg,
        image_label,
        host,
        allow_during_load=False,
        force_hq=True,
        prefer_disk_bypass=True,
    )
    if _iv_last_push_is_album_hq_for_current(host, parent_window, dlg):
        _iv_clear_album_hq_pending(host)
        _log_iv_hq_flush(
            "completed (album HQ on canvas)",
            parent_window=parent_window,
            host=host,
        )
    else:
        _log_iv_hq_flush(
            "push finished without album HQ on canvas (check dedup/defer logs)",
            parent_window=parent_window,
            host=host,
        )


def _flush_pending_iv_hq_artist_push(parent_window, dialog=None) -> None:
    """Lazy HQ artist subprocess push after mobile thumb is on the canvas."""
    if parent_window is None:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    host = getattr(parent_window, "_iv_canvas_host", None)
    if not _iv_offload_cover_push_allowed(host, dlg):
        if host is not None:
            host._iv_pending_hq_artist_push = False
        return
    if not getattr(host, "_iv_pending_hq_artist_push", False):
        return
    if not bool(getattr(dlg, "_image_viewer_showing_artist", False)):
        host._iv_pending_hq_artist_push = False
        return
    if not _iv_hq_flush_allowed(parent_window, dlg, host):
        _schedule_iv_hq_artist_flush(parent_window, dlg)
        return
    mobile_pm = _artist_mobile_pixmap_for_iv(parent_window, dlg)
    fn = getattr(parent_window, "artist_pixmap_for_image_viewer", None)
    hq_pm = None
    if callable(fn):
        try:
            key = getattr(parent_window, "_image_viewer_artist_bio_cache_key", None)
            hq_pm = fn(key or None)
        except Exception:
            hq_pm = None
    if hq_pm is None or hq_pm.isNull():
        host._iv_pending_hq_artist_push = False
        return
    if mobile_pm is not None and not _hq_pixmap_larger_than_mobile(mobile_pm, hq_pm):
        host._iv_pending_hq_artist_push = False
        return
    host._iv_pending_hq_artist_push = False
    bundle = getattr(dlg, "_iv_offload_bundle", None) or {}
    image_label = bundle.get("image_label")
    if image_label is None:
        image_label = getattr(parent_window, "_image_viewer_image_label", None)
    push_cover_image(
        parent_window,
        dlg,
        image_label,
        host,
        allow_during_load=False,
        force_artist_hq=True,
    )


def _finalize_iv_url_load_finish(parent_window, host) -> None:
    if not getattr(host, "_iv_url_load_finish_pending", False):
        return
    host._iv_url_load_finish_pending = False
    try:
        host.send_loading(False)
    except Exception:
        pass
    dlg = getattr(parent_window, "_image_viewer_dialog", None) if parent_window else None
    if dlg is not None:
        fn = getattr(dlg, "_iv_hide_url_loading_fn", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
    if parent_window is not None:
        _schedule_iv_hq_cover_flush(parent_window, dlg)
        _schedule_iv_hq_artist_flush(parent_window, dlg)


def dismiss_iv_url_loading_overlay_early(parent_window, *, reason: str = "autoplay") -> None:
    """Hide IV canvas URL loading when overlay autoplay starts (regular mode timing).

    Regular mode often runs autoplay from ``force_hide_overlay`` while ``is_loading`` is still
    true (cover-wait fade-in). IV subprocess loading should dismiss at the same moment, not when
    cover encode finishes or fade-in clears ``is_loading``.
    """
    dlg = getattr(parent_window, "_image_viewer_dialog", None)
    if dlg is None or not dlg.isVisible():
        return
    if not getattr(dlg, "_iv_canvas_offload_active", False):
        return
    host = getattr(parent_window, "_iv_canvas_host", None)
    if host is None or not host.active:
        return
    if getattr(host, "_iv_early_url_loading_dismissed", False):
        return
    host._iv_early_url_loading_dismissed = True
    host._iv_url_load_finish_pending = False
    try:
        host.send_loading(False)
    except Exception:
        pass
    fn = getattr(dlg, "_iv_hide_url_loading_fn", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass
    logger.debug("[LoadOverlay] IV canvas loading dismissed early (%s)", reason)
    if getattr(host, "_iv_pending_hq_cover_after_load", False):
        _schedule_iv_hq_cover_flush(parent_window, dlg)
    if getattr(host, "_iv_pending_hq_artist_push", False):
        _schedule_iv_hq_artist_flush(parent_window, dlg)


def _begin_iv_url_load_finish(parent_window, dlg, host) -> None:
    if getattr(host, "_iv_early_url_loading_dismissed", False):
        host._iv_early_url_loading_dismissed = False
        restore_fn = getattr(dlg, "_iv_restore_chrome_after_url_load_fn", None)
        if callable(restore_fn):
            try:
                restore_fn()
            except Exception:
                pass
        flush_deferred_iv_cover_push(parent_window, dlg)
        _schedule_iv_hq_cover_flush(parent_window, dlg)
        _schedule_iv_hq_artist_flush(parent_window, dlg)
        return
    host._iv_url_load_finish_pending = True
    _finalize_iv_url_load_finish(parent_window, host)
    QTimer.singleShot(0, lambda pw=parent_window, d=dlg: flush_deferred_iv_cover_push(pw, d))


def sync_iv_canvas_url_loading_from_main(parent_window) -> None:
    """Mirror main-window URL loading state to the IV canvas subprocess."""
    dlg = getattr(parent_window, "_image_viewer_dialog", None)
    if dlg is None or not dlg.isVisible():
        return
    if not getattr(dlg, "_iv_canvas_offload_active", False):
        return
    host = getattr(parent_window, "_iv_canvas_host", None)
    if host is None or not host.active:
        return
    loading = bool(getattr(parent_window, "is_loading", False))
    was_loading = bool(getattr(host, "_iv_url_sync_loading", False))
    host._iv_url_sync_loading = loading
    if loading:
        host._iv_url_load_finish_pending = False
        had_pending_hq = bool(getattr(host, "_iv_pending_hq_cover_after_load", False))
        _cancel_iv_hq_flush_timers(host)
        if had_pending_hq:
            _log_iv_hq_flush(
                "URL loading started (cancelled HQ timer; pending preserved)",
                parent_window=parent_window,
                host=host,
                extra=_iv_hq_flush_loading_detail(parent_window, host),
            )
        host._iv_early_url_loading_dismissed = False
        host._iv_chrome_url_load_restored = False
        try:
            host.send_playback(0, 0, False)
        except Exception:
            pass
        try:
            host.send_loading(True)
        except Exception:
            pass
        fn = getattr(dlg, "_iv_force_hide_chrome_fn", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
        fn = getattr(dlg, "_iv_show_url_loading_fn", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
    elif was_loading:
        _begin_iv_url_load_finish(parent_window, dlg, host)


def flush_deferred_iv_cover_push(parent_window, dialog=None) -> None:
    """Push cover to subprocess after URL load completes (deferred while is_loading)."""
    host = getattr(parent_window, "_iv_canvas_host", None)
    if host is None or not host.active:
        return
    pending = getattr(host, "_pending_cover_push", None)
    deferred = bool(getattr(host, "_cover_push_deferred", False))
    if not deferred and not pending:
        return
    dlg = dialog or getattr(parent_window, "_image_viewer_dialog", None)
    if dlg is None or not getattr(dlg, "_iv_canvas_offload_active", False):
        host._cover_push_deferred = False
        host._pending_cover_push = None
        return
    host._cover_push_deferred = False
    if pending and isinstance(pending, tuple) and len(pending) == 3:
        path, fit_contain, push_key = pending
        host._pending_cover_push = None
        host._last_cover_push_key = push_key
        logical = _iv_cover_push_logical_key(push_key)
        if logical is not None:
            host._cover_delivery_pending_logical = logical
        host.send_cover(path, fit_contain=fit_contain)
        w, h, _, _, _ = push_key
        logger.debug(
            "IV canvas: flushed deferred cover to subprocess (%sx%s fit_contain=%s)",
            w,
            h,
            fit_contain,
        )
        parent_window = getattr(host, "_parent_window", None)
        if getattr(host, "_iv_url_load_finish_pending", False) and parent_window:
            _finalize_iv_url_load_finish(parent_window, host)
        return
    bundle = getattr(dlg, "_iv_offload_bundle", None) or {}
    image_label = bundle.get("image_label")
    if image_label is None:
        image_label = getattr(parent_window, "_image_viewer_image_label", None)
    host._allow_cover_during_load_flush = True
    try:
        if _iv_last_push_is_album_hq_for_current(host, parent_window, dlg):
            logger.debug(
                "IV canvas: skip deferred mobile push (HQ already on canvas)"
            )
            return
        _iv_reset_cover_push_dedup(host)
        push_cover_image(parent_window, dlg, image_label, host, allow_during_load=True)
    finally:
        host._allow_cover_during_load_flush = False


def _pixmap_push_key(
    pm: QPixmap, *, fit_contain: bool, art_scope: str
) -> tuple[int, int, bool, int, str]:
    try:
        cache_key = int(pm.cacheKey())
    except Exception:
        cache_key = 0
    return _image_push_key(
        pm.width(),
        pm.height(),
        fit_contain=fit_contain,
        art_scope=art_scope,
        source_key=cache_key,
    )


def _iv_cover_dedup_blocks_push(
    host, push_key: tuple[int, int, bool, int, str]
) -> bool:
    """True when an identical cover IPC was already delivered this IV session."""
    if _iv_cover_delivery_in_flight(host, push_key):
        return True
    if not _iv_cover_logical_already_delivered(host, push_key):
        return False
    # Warm pool clears subprocess art; reclaim must resend even if logical key matches.
    if getattr(host, "_iv_warm_reclaim_pending", False):
        return False
    return True


def _attempt_iv_cover_push(
    host,
    parent_window,
    dialog,
    *,
    push_key: tuple[int, int, bool, int, str],
    path: Optional[str],
    fit_contain: bool,
    allow_during_load: bool,
    force_hq: bool,
    force_artist_hq: bool,
    force_push: bool,
    showing_artist: bool,
    disk_bypass: bool = False,
) -> bool:
    """Try session cache, disk bypass, dedup, or defer. True = no encode needed."""
    host._cover_push_desired_key = push_key
    if _iv_skip_redundant_album_mobile_push(
        host,
        parent_window,
        dialog,
        push_key,
        force_hq=force_hq,
        force_artist_hq=force_artist_hq,
        showing_artist=showing_artist,
    ):
        scope = push_key[4] if len(push_key) > 4 else ""
        if _iv_last_push_is_album_hq_for_current(host, parent_window, dialog):
            logger.debug(
                "IV canvas: skip mobile push (HQ already on canvas scope=%s)",
                scope,
            )
        else:
            logger.debug(
                "IV canvas: skip redundant mobile push (HQ pending scope=%s)",
                scope,
            )
        return True
    cached = _cover_push_cache_get(host, push_key)
    if cached is not None:
        if _iv_cover_dedup_blocks_push(host, push_key) and not force_push:
            w, h, _, _, scope = push_key
            if _iv_cover_logical_already_delivered(host, push_key):
                _maybe_clear_album_hq_pending_for_scope(
                    host, scope, parent_window, dialog
                )
            logger.debug(
                "IV canvas: skip duplicate cover push (%sx%s scope=%s)",
                w,
                h,
                scope,
            )
            return True
        deliver_path, cached_fc = cached
        w, h, _, _, _ = push_key
        logger.debug(
            "IV canvas: reused cached cover encode (%sx%s fit_contain=%s)",
            w,
            h,
            cached_fc,
        )
        _invalidate_cover_push_inflight(host)
        _deliver_cover_push(
            host, deliver_path, cached_fc, push_key, force_push=force_push
        )
        if not force_hq and not force_artist_hq and not showing_artist:
            _ensure_iv_album_hq_upgrade_scheduled(parent_window, dialog, host)
        return True
    if disk_bypass and path:
        if _iv_cover_dedup_blocks_push(host, push_key) and not force_push:
            w, h, _, _, scope = push_key
            if _iv_cover_logical_already_delivered(host, push_key):
                _maybe_clear_album_hq_pending_for_scope(
                    host, scope, parent_window, dialog
                )
            logger.debug(
                "IV canvas: skip duplicate cover push (%sx%s scope=%s)",
                w,
                h,
                scope,
            )
            return True
        if getattr(host, "_iv_warm_reclaim_pending", False):
            host._iv_warm_reclaim_pending = False
            logger.debug("IV canvas: warm reclaim — resend cover after standby")
        w, h, _, _, scope = push_key
        logger.debug(
            "IV canvas: bypass encode — using player disk cover (%sx%s scope=%s)",
            w,
            h,
            scope,
        )
        _invalidate_cover_push_inflight(host)
        _cover_push_cache_put(host, push_key, path, fit_contain=fit_contain)
        _deliver_cover_push(
            host, path, fit_contain, push_key, force_push=force_push
        )
        if not force_hq and not force_artist_hq and not showing_artist:
            _ensure_iv_album_hq_upgrade_scheduled(parent_window, dialog, host)
        return True
    if _iv_cover_dedup_blocks_push(host, push_key) and not force_push:
        if not getattr(host, "_cover_push_deferred", False):
            if getattr(host, "_iv_url_load_finish_pending", False):
                pw = getattr(host, "_parent_window", None)
                if pw:
                    _finalize_iv_url_load_finish(pw, host)
            elif not force_hq and not force_artist_hq:
                if showing_artist and getattr(host, "_iv_pending_hq_artist_push", False):
                    _schedule_iv_hq_artist_flush(parent_window, dialog)
        if _iv_cover_logical_already_delivered(host, push_key):
            scope = push_key[4] if len(push_key) > 4 else ""
            _maybe_clear_album_hq_pending_for_scope(
                host, scope, parent_window, dialog
            )
        return True
    if getattr(host, "_last_cover_push_key", None) == push_key and not force_push:
        if not getattr(host, "_cover_push_deferred", False):
            if getattr(host, "_iv_url_load_finish_pending", False):
                pw = getattr(host, "_parent_window", None)
                if pw:
                    _finalize_iv_url_load_finish(pw, host)
            elif not force_hq and not force_artist_hq:
                if showing_artist and getattr(host, "_iv_pending_hq_artist_push", False):
                    _schedule_iv_hq_artist_flush(parent_window, dialog)
        return True
    if (
        not allow_during_load
        and _main_window_url_loading(parent_window)
        and not force_hq
        and not force_artist_hq
    ):
        host._cover_push_deferred = True
        return True
    return False


def _cover_encode_path(
    session_id: str, push_key: tuple[int, int, bool, int, str], *, jpeg: bool
) -> Path:
    w, h, fc, ck, scope = push_key
    ext = "jpg" if jpeg else "png"
    tag = "contain" if fc else "fill"
    scope_hash = hashlib.md5(scope.encode("utf-8")).hexdigest()[:12]
    return (
        _session_dir(session_id)
        / f"cover_{w}x{h}_{tag}_{ck & 0xFFFFFFFF:08x}_{scope_hash}.{ext}"
    )


def _cover_push_cache_get(
    host, push_key: tuple[int, int, bool, int, str]
) -> Optional[tuple[str, bool]]:
    cache = getattr(host, "_cover_push_file_cache", None)
    if isinstance(cache, dict):
        entry = cache.get(push_key)
        if entry:
            path, fit_contain = entry
            if path and os.path.isfile(path):
                return str(path), bool(fit_contain)
            cache.pop(push_key, None)
    _, _, fit_contain, _, _ = push_key
    from modules.iv_canvas_startup import iv_canvas_startup_step_enabled

    use_jpeg = iv_canvas_startup_step_enabled(4)
    for jpeg in (use_jpeg, not use_jpeg):
        path = _cover_encode_path(host.session_id, push_key, jpeg=jpeg)
        if path.is_file():
            _cover_push_cache_put(host, push_key, str(path), fit_contain=fit_contain)
            return str(path), bool(fit_contain)
    return None


def _cover_push_cache_put(
    host,
    push_key: tuple[int, int, bool, int, str],
    path: str,
    *,
    fit_contain: bool,
) -> None:
    cache = getattr(host, "_cover_push_file_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        host._cover_push_file_cache = cache
    cache[push_key] = (str(path), bool(fit_contain))


def _deliver_cover_push(
    host,
    path: str,
    fit_contain: bool,
    push_key: tuple[int, int, bool, int, str],
    *,
    force_push: bool = False,
) -> bool:
    dlg = getattr(host, "_dialog", None)
    parent_window = getattr(host, "_parent_window", None)
    if not host.active:
        return False
    if not _iv_offload_cover_push_allowed(host, dlg):
        return False
    w, h, _, _, scope = push_key
    if not force_push and _iv_cover_dedup_blocks_push(host, push_key):
        logger.debug(
            "IV canvas: skip duplicate cover push (%sx%s fit_contain=%s scope=%s)",
            w,
            h,
            fit_contain,
            scope,
        )
        if _iv_cover_logical_already_delivered(host, push_key):
            _maybe_clear_album_hq_pending_for_scope(
                host, str(scope or ""), parent_window, dlg
            )
        return False
    host._pending_cover_push = None
    host._cover_push_desired_key = push_key
    host._last_cover_push_key = push_key
    logical = _iv_cover_push_logical_key(push_key)
    if logical is not None:
        host._cover_delivery_pending_logical = logical
    if getattr(host, "_iv_warm_reclaim_pending", False):
        host._iv_warm_reclaim_pending = False
    host.send_cover(path, fit_contain=fit_contain)
    logger.debug(
        "IV canvas: pushed cover to subprocess (%sx%s fit_contain=%s scope=%s)",
        w,
        h,
        fit_contain,
        scope,
    )
    _maybe_clear_album_hq_pending_for_scope(host, str(scope or ""), parent_window, dlg)
    if dlg is not None and hasattr(host, "_stack_chrome_once_at_iv_open"):
        try:
            host._stack_chrome_once_at_iv_open(dlg)
        except Exception:
            pass
    # Chrome reveal waits for subprocess canvas_presented (visible + cover), not send.
    if getattr(host, "_iv_url_load_finish_pending", False) and parent_window:
        _finalize_iv_url_load_finish(parent_window, host)
    return True


_IV_SETTINGS_KEYS = (
    "image_viewer_visualization",
    "image_viewer_viz_fps",
    "image_viewer_viz_use_theme_colors",
    "image_viewer_particle_count",
    "image_viewer_particle_speed",
    "image_viewer_particle_size",
    "image_viewer_particle_max_count",
    "image_viewer_progress_ring_playhead_highlight",
    "image_viewer_progress_ring_motion",
    "image_viewer_auto_particle_guard",
    "image_viewer_auto_fps_guard",
    "image_viewer_status_display",
    "image_viewer_atmosphere_engine",
    "image_viewer_atmosphere_mode",
    "image_viewer_particles",
    "image_viewer_shader_effects_enabled",
    "image_viewer_shader_use_theme_colors",
    "image_viewer_shader_cycle_enabled",
    "image_viewer_shader_cycle_trigger",
    "image_viewer_shader_cycle_interval_sec",
    "image_viewer_shader_cycle_pool",
    "image_viewer_shader_cycle_order",
    "image_viewer_classic_use_theme_colors",
    "image_viewer_classic_cycle_enabled",
    "image_viewer_classic_cycle_trigger",
    "image_viewer_classic_cycle_interval_sec",
    "image_viewer_classic_cycle_order",
    "image_viewer_shader_render_max_edge",
    "image_viewer_shader_render_native",
    "image_viewer_shader_render_max_edge_windowed",
    "image_viewer_shader_render_native_windowed",
    "image_viewer_fullscreen_blurred_letterbox",
    "image_viewer_artist_stretch",
)

_DEBUG_MODES = frozenset({"off", "canvas_only", "chrome_only"})


def _session_dir(session_id: str) -> Path:
    root = Path(tempfile.gettempdir()) / "beni_iv_canvas" / str(session_id)
    root.mkdir(parents=True, exist_ok=True)
    return root


def cleanup_iv_canvas_session_dir(session_id: str, *, remove_root: bool = False) -> None:
    """Drop encode-cache files for a canvas session (park) or the whole dir (stop)."""
    if not session_id:
        return
    root = Path(tempfile.gettempdir()) / "beni_iv_canvas" / str(session_id)
    if not root.exists():
        return
    try:
        if remove_root:
            shutil.rmtree(root, ignore_errors=True)
            return
        for child in root.iterdir():
            try:
                if child.is_file() or child.is_symlink():
                    child.unlink(missing_ok=True)
                elif child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
            except Exception:
                pass
    except Exception as exc:
        logger.debug("IV canvas session dir cleanup failed: %s", exc)


def snapshot_iv_settings(settings: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in _IV_SETTINGS_KEYS:
        if key in settings:
            out[key] = settings[key]
    return out


def iv_canvas_debug_mode(settings: Optional[dict[str, Any]] = None) -> str:
    """Debug split: off | canvas_only (subprocess only) | chrome_only (hole, no subprocess)."""
    env = str(os.environ.get("BANDCAMP_IV_CANVAS_DEBUG", "") or "").strip().lower()
    if env in _DEBUG_MODES:
        return env
    mode = "off"
    if settings:
        mode = str(settings.get("image_viewer_canvas_subprocess_debug", "off") or "off").strip().lower()
    if mode not in _DEBUG_MODES:
        mode = "off"
    return mode


def iv_canvas_offload_blocks_main_viz(dialog) -> bool:
    """True while subprocess canvas owns cover/viz (pending connect or active)."""
    return bool(
        getattr(dialog, "_iv_canvas_offload_active", False)
        or getattr(dialog, "_iv_canvas_offload_pending", False)
        or getattr(dialog, "_iv_canvas_chrome_only_debug", False)
    )


def mark_iv_canvas_offload_pending(dialog, enabled: bool) -> None:
    if enabled:
        dialog._iv_canvas_offload_pending = True
        bundle = getattr(dialog, "_iv_offload_bundle", None)
        if bundle:
            _stop_main_iv_viz_layers(bundle)
            from modules.iv_canvas_startup import iv_canvas_startup_step_enabled

            if not iv_canvas_startup_step_enabled(3):
                open_main_canvas_hole(dialog, bundle)
    else:
        dialog._iv_canvas_offload_pending = False
    pw = getattr(dialog, "_image_viewer_parent_window", None)
    if pw is not None and hasattr(pw, "sync_iv_offload_pin_ui"):
        try:
            QTimer.singleShot(0, lambda p=pw, d=dialog: p.sync_iv_offload_pin_ui(d))
        except Exception:
            pass


def hold_iv_chrome_until_canvas_ready(dialog) -> None:
    """Keep IV dialog transparent until canvas presents with cover (or failsafe)."""
    if dialog is None:
        return
    dialog._iv_entry_chrome_held = True
    try:
        dialog.setWindowOpacity(0.0)
    except Exception:
        pass


def reveal_iv_chrome_with_canvas(dialog, parent_window=None) -> None:
    """Reveal IV dialog chrome together with canvas after canvas presents cover."""
    if dialog is None:
        return
    if not getattr(dialog, "_iv_entry_chrome_held", False):
        return
    dialog._iv_entry_chrome_held = False
    debug = iv_canvas_debug_mode(
        getattr(parent_window, "settings", None) if parent_window else None
    )
    if debug == "canvas_only":
        # Still map the canvas window; chrome stays hidden in this debug mode.
        try:
            host = getattr(parent_window, "_iv_canvas_host", None) if parent_window else None
            if host is None:
                host = getattr(dialog, "_iv_canvas_host", None)
            if host is not None and hasattr(host, "send_canvas_show"):
                host.send_canvas_show()
        except Exception:
            pass
        return
    # Build player + playlist (and modal) while still invisible, then flip opacity once.
    try:
        fn = getattr(dialog, "_iv_apply_entry_chrome_visibility", None)
        if callable(fn):
            fn()
    except Exception:
        pass
    try:
        dialog.setWindowOpacity(1.0)
    except Exception:
        pass
    # Map canvas in the same turn so chrome + canvas appear together.
    try:
        host = getattr(parent_window, "_iv_canvas_host", None) if parent_window else None
        if host is None:
            host = getattr(dialog, "_iv_canvas_host", None)
        if host is not None and hasattr(host, "send_canvas_show"):
            host.send_canvas_show()
    except Exception:
        pass
    try:
        if parent_window is not None and hasattr(parent_window, "_raise_iv_canvas_chrome_stack"):
            parent_window._raise_iv_canvas_chrome_stack(dialog)
    except Exception:
        pass


def _stop_main_iv_viz_layers(bundle: dict[str, Any]) -> None:
    viz_overlay = bundle.get("viz_overlay")
    viz_timer = bundle.get("viz_update_timer")
    shader_getter = bundle.get("shader_getter")
    if viz_timer is not None:
        try:
            viz_timer.stop()
        except Exception:
            pass
    if viz_overlay is not None:
        try:
            viz_overlay.hide()
        except Exception:
            pass
    if callable(shader_getter):
        try:
            sw = shader_getter()
            if sw is not None:
                try:
                    sw.set_atmosphere("none", "none")
                except Exception:
                    pass
                try:
                    sw.hide()
                    sw.update()
                except Exception:
                    pass
        except Exception:
            pass


def clear_main_cover_window_drag_state(parent_window, dialog=None) -> None:
    """Drop stale main-process cover window-drag state (subprocess owns cover moves)."""
    dlg = dialog
    if dlg is None and parent_window is not None:
        dlg = getattr(parent_window, "_image_viewer_dialog", None)
    image_label = None
    if dlg is not None:
        image_label = getattr(dlg, "_image_viewer_image_label", None)
    if image_label is None and parent_window is not None:
        image_label = getattr(parent_window, "_image_viewer_image_label", None)
    if image_label is None:
        return
    for attr, value in (
        ("_is_window_dragging", False),
        ("_window_drag_start_global", None),
        ("_dialog_pos_at_drag_start", None),
        ("_window_drag_chrome_notified", False),
        ("_is_panning", False),
        ("_click_start_pos", None),
        ("_last_pan_point", None),
    ):
        try:
            setattr(image_label, attr, value)
        except Exception:
            pass
    try:
        timer = getattr(image_label, "_pan_delay_timer", None)
        if timer is not None:
            timer.stop()
    except Exception:
        pass


def open_main_canvas_hole(dialog, bundle: dict[str, Any]) -> None:
    """Main IV: transparent center hole — chrome only, no local cover paint."""
    image_label = bundle.get("image_label")
    if image_label is None:
        return
    restore = getattr(dialog, "_iv_canvas_offload_restore", None)
    if not isinstance(restore, dict):
        restore = {}
        dialog._iv_canvas_offload_restore = restore
    if restore.get("hole_open"):
        return

    restore["paintEvent"] = image_label.paintEvent
    orig_update_display = getattr(image_label, "_update_display", None)
    if callable(orig_update_display):
        restore["_update_display"] = orig_update_display

        def _hole_update_display():
            orig_update_display()
            _clear_label_visible_pixmap(image_label)

        image_label._update_display = _hole_update_display

    def _transparent_paint(event):
        return

    image_label.paintEvent = _transparent_paint
    restore["label_auto_fill"] = image_label.autoFillBackground()
    image_label.setAutoFillBackground(False)
    image_label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    restore["label_transparent_mouse"] = image_label.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents
    )
    image_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    restore["label_stylesheet"] = image_label.styleSheet()
    image_label.setStyleSheet("background: transparent;")
    _clear_label_visible_pixmap(image_label)
    clear_main_cover_window_drag_state(None, dialog)

    restore["dialog_translucent"] = dialog.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    restore["dialog_auto_fill"] = dialog.autoFillBackground()
    dialog.setAutoFillBackground(False)
    restore["dialog_stylesheet"] = dialog.styleSheet()
    if "background:" not in (dialog.styleSheet() or "").lower():
        dialog.setStyleSheet((dialog.styleSheet() or "") + " QDialog { background: transparent; }")

    blur = getattr(dialog, "_iv_chrome_blur_controller", None)
    if blur is not None:
        restore["blur_suppressed"] = bool(getattr(blur, "_blur_suppressed", False))
        try:
            blur._blur_suppressed = True
            blur.invalidate_cache()
        except Exception:
            pass

    loading = bundle.get("loading_overlay")
    if loading is not None:
        try:
            restore["loading_visible"] = loading.isVisible()
        except Exception:
            pass

    restore["hole_open"] = True
    logger.debug("IV canvas: main cover hole open (chrome-only center)")


def close_main_canvas_hole(dialog, restore: dict[str, Any]) -> None:
    if not restore.get("hole_open"):
        return
    image_label = getattr(dialog, "_image_viewer_image_label", None)
    if image_label is None:
        bundle = getattr(dialog, "_iv_offload_bundle", {}) or {}
        image_label = bundle.get("image_label")
    if image_label is not None and "paintEvent" in restore:
        image_label.paintEvent = restore["paintEvent"]
    if image_label is not None and "label_auto_fill" in restore:
        image_label.setAutoFillBackground(restore["label_auto_fill"])
    if image_label is not None and "label_stylesheet" in restore:
        image_label.setStyleSheet(restore["label_stylesheet"])
    if image_label is not None and "label_transparent_mouse" in restore:
        image_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents,
            bool(restore["label_transparent_mouse"]),
        )
    if image_label is not None and "_update_display" in restore:
        image_label._update_display = restore["_update_display"]
    if "dialog_translucent" in restore and not restore["dialog_translucent"]:
        dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
    if "dialog_auto_fill" in restore:
        dialog.setAutoFillBackground(restore["dialog_auto_fill"])
    if "dialog_stylesheet" in restore:
        dialog.setStyleSheet(restore["dialog_stylesheet"])
    blur = getattr(dialog, "_iv_chrome_blur_controller", None)
    if blur is not None and "blur_suppressed" in restore:
        try:
            blur._blur_suppressed = restore["blur_suppressed"]
        except Exception:
            pass
    bundle = getattr(dialog, "_iv_offload_bundle", {}) or {}
    loading = bundle.get("loading_overlay")
    if loading is not None and restore.get("loading_visible"):
        try:
            loading.show()
        except Exception:
            pass
    restore.pop("hole_open", None)


def apply_chrome_only_debug(parent_window, dialog, bundle: dict[str, Any]) -> None:
    """Debug: IV chrome with a true empty hole — no subprocess, no main cover/viz."""
    dialog._iv_canvas_chrome_only_debug = True
    mark_iv_canvas_offload_pending(dialog, True)
    open_main_canvas_hole(dialog, bundle)
    try:
        dialog.setWindowOpacity(1.0)
    except Exception:
        pass
    logger.info(
        "IV canvas debug chrome_only: main center should be empty (desktop/black), not cover art"
    )


def hide_iv_chrome_for_canvas_debug(dialog, host) -> None:
    """Debug: hide IV chrome dialog; subprocess canvas is the only visible window."""
    try:
        dialog.hide()
    except Exception:
        pass
    try:
        if host is not None:
            host.sync_geometry(dialog)
    except Exception:
        pass
    logger.info("IV canvas debug canvas_only: chrome hidden — subprocess owns cover + effects")


def activate_iv_canvas_offload(parent_window, dialog, bundle: dict[str, Any], host) -> None:
    """Disable main-process cover/viz paint; mirror state to canvas subprocess."""
    if getattr(dialog, "_iv_canvas_offload_active", False):
        return
    image_label = bundle.get("image_label")
    if image_label is None or host is None:
        return

    dialog._iv_canvas_offload_active = True
    dialog._iv_canvas_offload_pending = False
    if not isinstance(getattr(dialog, "_iv_canvas_offload_restore", None), dict):
        dialog._iv_canvas_offload_restore = {}

    _stop_main_iv_viz_layers(bundle)
    open_main_canvas_hole(dialog, bundle)

    orig_update_display = getattr(image_label, "_update_display", None)

    def _update_display_proxy():
        if callable(orig_update_display):
            orig_update_display()
            _clear_label_visible_pixmap(image_label)
        try:
            push_cover_transform(parent_window, dialog, image_label, host)
        except Exception:
            pass

    if callable(orig_update_display):
        image_label._update_display = _update_display_proxy
        restore = dialog._iv_canvas_offload_restore
        if "_update_display" not in restore:
            restore["_update_display"] = orig_update_display

    ctrls = getattr(parent_window, "_image_viewer_controls", None) or {}
    orig_update_viz = ctrls.get("update_viz")
    orig_set_atmosphere = ctrls.get("set_atmosphere")
    orig_restart = ctrls.get("restart_viz_timer")

    def _update_viz_proxy(current_time, duration, is_playing=False):
        if _main_window_url_loading(parent_window):
            return
        # Host coalesces position ticks; play/pause/seek still go through immediately.
        host.send_playback(current_time, duration, is_playing)

    def _atmosphere_proxy(engine, mode, *, save=True):
        if save and parent_window is not None and hasattr(parent_window, "settings"):
            try:
                import modules.iv_shader_effects as ivs

                ivs.save_atmosphere_settings(parent_window.settings, engine, mode)
                if hasattr(parent_window, "save_settings"):
                    parent_window.save_settings()
            except Exception:
                pass
        sync_iv_canvas_subprocess(parent_window, dialog, host=host, settings=True, cover=False, transform=False)

    def _restart_proxy():
        sync_iv_canvas_subprocess(parent_window, dialog, host=host, settings=True, cover=False, transform=False)

    if callable(orig_update_viz):
        ctrls["update_viz"] = _update_viz_proxy
        dialog._iv_canvas_offload_restore["update_viz"] = orig_update_viz
    if callable(orig_set_atmosphere):
        ctrls["set_atmosphere"] = _atmosphere_proxy
        dialog._iv_canvas_offload_restore["set_atmosphere"] = orig_set_atmosphere
    if callable(orig_restart):
        ctrls["restart_viz_timer"] = _restart_proxy
        dialog._iv_canvas_offload_restore["restart_viz_timer"] = orig_restart

    apply_fn = bundle.get("apply_cover_image")
    if callable(apply_fn):
        orig_apply = apply_fn

        def _apply_cover_proxy(**kwargs):
            orig_apply(**kwargs)
            _clear_label_visible_pixmap(image_label)
            url_loading = _main_window_url_loading(parent_window)
            push_cover_image(
                parent_window,
                dialog,
                image_label,
                host,
                allow_during_load=url_loading,
            )

        bundle["apply_cover_image"] = _apply_cover_proxy
        dialog._apply_iv_cover_image = _apply_cover_proxy
        dialog._iv_canvas_offload_restore["apply_cover_image"] = orig_apply

    host.push_palette(parent_window)
    url_loading = _main_window_url_loading(parent_window)
    if url_loading:
        sync_iv_canvas_url_loading_from_main(parent_window)
    # When HQ is already on disk/memory, skip the mobile flash on IV open (common case).
    hq_first_open = (
        not url_loading
        and not bool(getattr(dialog, "_image_viewer_showing_artist", False))
        and _iv_album_hq_upgrade_available(parent_window)
    )
    if hq_first_open:
        logger.debug("IV canvas: open HQ-first (HQ ready; skip mobile flash)")
    try:
        import time as _time

        dialog._iv_open_geometry_guard_until = _time.monotonic() + 0.6
    except Exception:
        pass
    push_cover_image(
        parent_window,
        dialog,
        image_label,
        host,
        allow_during_load=url_loading,
        force_hq=hq_first_open,
    )
    push_cover_transform(parent_window, dialog, image_label, host)
    host.push_settings(parent_window)

    pb = getattr(parent_window, "regular_player_widget", None)
    if pb is not None and hasattr(pb, "_update_playback_state"):
        try:
            pb._update_playback_state()
        except Exception:
            pass
    if parent_window is not None and hasattr(parent_window, "_kick_image_viewer_playback_viz_sync"):
        try:
            parent_window._kick_image_viewer_playback_viz_sync()
        except Exception:
            pass

    debug = iv_canvas_debug_mode(getattr(parent_window, "settings", None))
    if debug == "canvas_only":
        QTimer.singleShot(0, lambda: hide_iv_chrome_for_canvas_debug(dialog, host))
    else:
        # Keep dialog transparent until canvas presents with cover so chrome
        # and canvas appear together (avoid chrome-only flash on warm/cold open).
        hold_iv_chrome_until_canvas_ready(dialog)
        try:
            host.sync_geometry(dialog)
        except Exception:
            pass
        # Failsafe: never leave the user with an invisible IV if present ack stalls.
        QTimer.singleShot(
            2500,
            lambda d=dialog, pw=parent_window: reveal_iv_chrome_with_canvas(d, pw),
        )
        # No cover work and no prior push — empty art; don't wait the full failsafe.
        if not _host_cover_work_pending(host) and getattr(
            host, "_last_cover_push_key", None
        ) is None:
            QTimer.singleShot(
                50, lambda d=dialog, pw=parent_window: reveal_iv_chrome_with_canvas(d, pw)
            )

    logger.info("IV canvas offload active (cover + viz in subprocess)")
    try:
        from modules.player_widgets import iv_manual_hover_offload_started

        iv_manual_hover_offload_started(dialog, parent_window=parent_window)
    except Exception:
        pass
    if parent_window is not None and hasattr(parent_window, "sync_iv_offload_pin_ui"):
        try:
            parent_window.sync_iv_offload_pin_ui(dialog)
        except Exception:
            pass
    # Corner grips + explicit QSizeGrip own resize when subprocess is active.
    try:
        raise_fn = getattr(dialog, "_iv_raise_corner_grips", None)
        if callable(raise_fn):
            raise_fn()
    except Exception:
        pass


def deactivate_iv_canvas_offload(dialog) -> None:
    restore = getattr(dialog, "_iv_canvas_offload_restore", {}) or {}
    pw = getattr(dialog, "_image_viewer_parent_window", None)
    if pw is not None:
        host = getattr(pw, "_iv_canvas_host", None)
        if host is not None:
            host._iv_pending_hq_cover_after_load = False
            host._iv_pending_hq_artist_push = False
            _cancel_iv_hq_flush_timers(host)
    if not getattr(dialog, "_iv_canvas_offload_active", False):
        dialog._iv_canvas_offload_pending = False
        if getattr(dialog, "_iv_canvas_chrome_only_debug", False):
            close_main_canvas_hole(dialog, restore)
            dialog._iv_canvas_chrome_only_debug = False
        return

    image_label = getattr(dialog, "_image_viewer_image_label", None)
    if image_label is None:
        bundle = getattr(dialog, "_iv_offload_bundle", {}) or {}
        image_label = bundle.get("image_label")
    if image_label is not None and "_update_display" in restore:
        image_label._update_display = restore["_update_display"]
    pw = getattr(dialog, "_image_viewer_parent_window", None)
    if pw is not None:
        ctrls = getattr(pw, "_image_viewer_controls", None) or {}
        for key in ("update_viz", "set_atmosphere", "restart_viz_timer"):
            if key in restore:
                ctrls[key] = restore[key]
    if "apply_cover_image" in restore:
        dialog._apply_iv_cover_image = restore["apply_cover_image"]
    close_main_canvas_hole(dialog, restore)
    dialog._iv_canvas_offload_active = False
    dialog._iv_canvas_offload_pending = False
    dialog._iv_canvas_chrome_only_debug = False
    dialog._iv_os_minimized = False
    dialog._iv_canvas_offload_restore = {}
    try:
        from modules.player_widgets import iv_manual_hover_offload_stopped

        iv_manual_hover_offload_stopped(dialog)
    except Exception:
        pass
    if pw is not None and hasattr(pw, "sync_iv_offload_pin_ui"):
        try:
            pw.sync_iv_offload_pin_ui(dialog)
        except Exception:
            pass
    try:
        raise_fn = getattr(dialog, "_iv_raise_corner_grips", None)
        if callable(raise_fn):
            raise_fn()
    except Exception:
        pass


def push_cover_image(
    parent_window,
    dialog,
    image_label,
    host,
    *,
    allow_during_load: bool = False,
    force_hq: bool = False,
    force_artist_hq: bool = False,
    force_push: bool = False,
    prefer_disk_bypass: bool = False,
) -> None:
    if not _iv_offload_cover_push_allowed(host, dialog):
        return
    showing_artist = bool(getattr(dialog, "_image_viewer_showing_artist", False))
    deferred_hq_open = False

    if force_artist_hq and showing_artist:
        pm = _resolve_iv_cover_pixmap(
            dialog,
            image_label,
            parent_window,
            force_artist_hq=True,
        )
    elif force_hq and not showing_artist:
        if not _iv_album_cover_page_ready(parent_window):
            host._iv_pending_hq_cover_after_load = True
            _schedule_iv_hq_cover_flush(parent_window, dialog)
            return
        pm = _resolve_iv_cover_pixmap(
            dialog,
            image_label,
            parent_window,
            force_hq=True,
        )
    elif showing_artist:
        pm = _resolve_iv_cover_pixmap(dialog, image_label, parent_window)
        if pm is None or pm.isNull():
            logger.debug(
                "IV canvas: skip artist cover push (no trusted thumb yet; keep subprocess art)"
            )
            return
        mobile_pm = pm
        fn = getattr(parent_window, "artist_pixmap_for_image_viewer", None)
        hq_pm = None
        if callable(fn):
            try:
                key = getattr(parent_window, "_image_viewer_artist_bio_cache_key", None)
                hq_pm = fn(key or None)
            except Exception:
                hq_pm = None
        if _hq_pixmap_larger_than_mobile(mobile_pm, hq_pm):
            try:
                dialog._artist_bio_pixmap = hq_pm
            except Exception:
                pass
            host._iv_pending_hq_artist_push = True
    else:
        # Never downgrade after HQ is on the canvas (including load-finish flush paths).
        if (
            not force_hq
            and not force_push
            and _iv_album_cover_page_ready(parent_window)
            and _iv_last_push_is_album_hq_for_current(host, parent_window, dialog)
        ):
            return
        mobile_pm = _mobile_cover_pixmap_for_iv(parent_window)
        if mobile_pm is None or mobile_pm.isNull():
            if not _iv_album_cover_page_ready(parent_window):
                logger.debug(
                    "IV canvas: skip cover push (waiting for page art; keep subprocess art)"
                )
                return
            pm = _resolve_iv_cover_pixmap(
                dialog,
                image_label,
                parent_window,
                prefer_mobile=True,
            )
            if pm is None or pm.isNull():
                logger.debug(
                    "IV canvas: skip cover push (no trusted pixmap yet; keep subprocess art)"
                )
                return
            mobile_pm = pm
        else:
            pm = mobile_pm
        hq_pm = (
            _album_hq_pixmap_for_iv(parent_window)
            if _iv_album_cover_page_ready(parent_window)
            else None
        )
        if _hq_pixmap_larger_than_mobile(mobile_pm, hq_pm):
            _stash_iv_album_hq(dialog, image_label, hq_pm)
            host._iv_pending_hq_cover_after_load = True
            deferred_hq_open = True
            pm = mobile_pm
        elif _iv_album_hq_tier_available(parent_window):
            host._iv_pending_hq_cover_after_load = True

    if pm is None or pm.isNull():
        logger.debug(
            "IV canvas: skip cover push (no pixmap after resolve; keep subprocess art)"
        )
        return

    art_scope = _iv_push_art_scope(
        parent_window,
        dialog,
        showing_artist=showing_artist,
        force_hq=force_hq,
        force_artist_hq=force_artist_hq,
    )
    fit_contain = bool(getattr(image_label, "_fit_contain", False))

    disk_path = _iv_cover_disk_path_for_scope(parent_window, art_scope)
    disk_ok = prefer_disk_bypass or _iv_disk_bypass_safe_for_scope(
        parent_window, art_scope
    )
    if disk_path and disk_ok:
        dw, dh = _image_file_pixel_size(disk_path)
        if dw > 0 and dh > 0:
            disk_push_key = _disk_file_push_key(
                disk_path, dw, dh, fit_contain, art_scope
            )
            if _attempt_iv_cover_push(
                host,
                parent_window,
                dialog,
                push_key=disk_push_key,
                path=disk_path,
                fit_contain=fit_contain,
                allow_during_load=allow_during_load,
                force_hq=force_hq,
                force_artist_hq=force_artist_hq,
                force_push=force_push,
                showing_artist=showing_artist,
                disk_bypass=True,
            ):
                return

    img = pm.toImage()
    if img.isNull():
        logger.debug("IV canvas: cover toImage failed")
        return
    if art_scope.startswith("album:hq:"):
        img = _iv_cap_image_long_edge(img, _IV_HQ_COVER_MAX_PIXEL_DIM)
        if img.isNull():
            logger.debug("IV canvas: HQ cover downscale failed")
            return
    try:
        source_key = int(pm.cacheKey())
    except Exception:
        source_key = 0
    push_key = _image_push_key(
        img.width(),
        img.height(),
        fit_contain=fit_contain,
        art_scope=art_scope,
        source_key=source_key,
    )
    if _attempt_iv_cover_push(
        host,
        parent_window,
        dialog,
        push_key=push_key,
        path=None,
        fit_contain=fit_contain,
        allow_during_load=allow_during_load,
        force_hq=force_hq,
        force_artist_hq=force_artist_hq,
        force_push=force_push,
        showing_artist=showing_artist,
    ):
        return
    from modules.iv_canvas_startup import iv_canvas_startup_step_enabled

    use_jpeg = iv_canvas_startup_step_enabled(4)
    path = _cover_encode_path(host.session_id, push_key, jpeg=use_jpeg)
    if image_label is not None and not deferred_hq_open and not force_hq:
        try:
            image_label._original_pixmap = pm
        except Exception:
            pass
    bridge = _ensure_cover_push_worker(host)
    host._cover_push_desired_key = push_key
    seq = _next_cover_push_seq(host)
    if allow_during_load:
        host._allow_cover_during_load_push = True
    QThreadPool.globalInstance().start(
        _IvCoverPushRunnable(
            bridge,
            seq,
            img,
            str(path),
            fit_contain=fit_contain,
            push_key=push_key,
            jpeg=use_jpeg,
        )
    )


def push_cover_transform(parent_window, dialog, image_label, host) -> None:
    if host is None or not host.active:
        return
    settings = getattr(parent_window, "settings", {}) or {}
    fullscreen = bool(dialog.windowState() & Qt.WindowState.WindowFullScreen)
    if fullscreen:
        fg = dialog.frameGeometry()
        cover_w = int(fg.width())
        cover_h = int(fg.height())
    else:
        cover_w = int(image_label.width())
        cover_h = int(image_label.height())
    host.send_cover_transform(
        zoom=float(getattr(image_label, "_zoom_factor", 1.0)),
        base_zoom=float(getattr(image_label, "_base_zoom_factor", 1.0)),
        min_zoom=float(getattr(image_label, "_min_zoom", 1.0)),
        pan_x=int(getattr(image_label, "_pan_offset", None).x() if getattr(image_label, "_pan_offset", None) else 0),
        pan_y=int(getattr(image_label, "_pan_offset", None).y() if getattr(image_label, "_pan_offset", None) else 0),
        fit_contain=bool(getattr(image_label, "_fit_contain", False)),
        letterbox_blur=bool(settings.get("image_viewer_fullscreen_blurred_letterbox", True)),
        width=cover_w,
        height=cover_h,
        fullscreen=fullscreen,
    )


def sync_iv_canvas_subprocess(
    parent_window,
    dialog=None,
    *,
    host=None,
    cover: bool = True,
    transform: bool = True,
    settings: bool = True,
    palette: bool = False,
    force_cover: bool = False,
) -> None:
    """Mirror IV chrome state to the canvas subprocess while offload is active."""
    dlg = dialog
    if dlg is None and parent_window is not None:
        dlg = getattr(parent_window, "_image_viewer_dialog", None)
    if dlg is None or not getattr(dlg, "_iv_canvas_offload_active", False):
        return
    h = host
    if h is None and parent_window is not None:
        h = getattr(parent_window, "_iv_canvas_host", None)
    if h is None or not h.active:
        return
    bundle = getattr(dlg, "_iv_offload_bundle", None) or {}
    image_label = bundle.get("image_label")
    if image_label is None and parent_window is not None:
        image_label = getattr(parent_window, "_image_viewer_image_label", None)
    if cover:
        push_cover_image(
            parent_window,
            dlg,
            image_label,
            h,
            force_push=bool(force_cover),
        )
    if transform:
        push_cover_transform(parent_window, dlg, image_label, h)
    if settings:
        h.push_settings(parent_window)
        h.push_palette(parent_window)
    if palette:
        h.push_palette(parent_window)


def sync_iv_canvas_subprocess_classic_settings(
    parent_window,
    dialog=None,
    *,
    host=None,
) -> None:
    """Push classic viz/particle tuning to the canvas subprocess (live slider updates)."""
    sync_iv_canvas_subprocess(
        parent_window,
        dialog,
        host=host,
        settings=True,
        cover=False,
        transform=False,
    )
