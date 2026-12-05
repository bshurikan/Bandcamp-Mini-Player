"""Connects ``PlaybackEngine`` to the player window's existing playback contract.

The window's navigation engine (repeat / shuffle / continuous / Super Shuffle), autoplay plan and UI polls
were written against page-script results. The bridge answers those with the same shapes from the
native engine, so the window keeps its policy code and only the transport changes.
"""

from __future__ import annotations

import html
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

from PySide6.QtCore import QObject

from modules.bandcamp_tracklist_extract import RESTART_SINGLE_TRACK_JS, TRACKLIST_EXTRACT_JS
from modules.bandcamp_tralbum_prefetch import BANDCAMP_COVER_ART_CAROUSEL_JS
from modules.native.engine import PlaybackEngine
from modules.native.release import Release
from modules.native.web_view_shim import NativeWebView

logger = logging.getLogger(__name__)


def native_playback_enabled(settings: dict) -> bool:
    try:
        return bool(settings.get("native_playback", True))
    except Exception:
        return True


def _format_release_date(raw: dict) -> str:
    current = raw.get("current") if isinstance(raw.get("current"), dict) else {}
    value = raw.get("album_release_date") or current.get("release_date") or raw.get("release_date")
    if value in (None, ""):
        return ""
    dt = None
    if isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
    else:
        for fmt in ("%d %b %Y %H:%M:%S %Z", "%d %b %Y %H:%M:%S GMT", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(str(value).strip(), fmt)
                break
            except ValueError:
                continue
    if dt is None:
        return ""
    return f"released {dt.strftime('%B')} {dt.day}, {dt.year}"


def _html_block(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        return ""
    return html.escape(text.strip()).replace("\r\n", "\n").replace("\n", "<br>")


class NativePlaybackBridge(QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.engine = PlaybackEngine(self._resolve, self)
        self.engine.auto_advance = False
        self.engine.releaseLoaded.connect(self._on_release_loaded)
        self.engine.loadFailed.connect(self._on_load_failed)
        self.engine.trackFinished.connect(self._on_track_finished)
        self.engine.errorOccurred.connect(self._on_error)
        self.engine.timingReported.connect(
            lambda t: logger.info("[Native] timing %s", t)
        )
        self.view: Optional[NativeWebView] = None
        self._nav_t0 = 0.0

    # ------------------------------------------------------------------ setup

    def create_web_view(self) -> NativeWebView:
        view = NativeWebView()
        view.script_handler = self._answer_script
        view.navigate_handler = self._navigate
        view.stop_handler = self.engine.stop
        self.view = view
        return view

    def _resolve(self, url: str, fresh: bool) -> Optional[dict]:
        w = self.window
        if fresh:
            try:
                key = w._normalize_album_cache_url(url)
                with w._release_metadata_lock:
                    w._release_metadata_memo.pop(key, None)
            except Exception:
                pass
        entry = w._release_metadata_fetch_blocking(url, timeout=20.0)
        tralbum = (entry or {}).get("tralbum") if entry else None
        if tralbum:
            return tralbum
        # Digest/helper can trip the shared Bandcamp budget; wait briefly and retry once so a
        # user click (e.g. Touched — Conduit) isn't a hard "No playable data" miss.
        try:
            from modules.bandcamp_tralbum_prefetch import (
                bandcamp_rate_limit_remaining_sec,
                bandcamp_rate_limited,
            )

            if bandcamp_rate_limited():
                rem = float(bandcamp_rate_limit_remaining_sec() or 0.0)
                wait_s = max(0.5, min(8.0, rem if rem > 0 else 1.5))
                logger.info(
                    "[Native] rate-limited during resolve; retrying %s in %.1fs",
                    url[:80],
                    wait_s,
                )
                time.sleep(wait_s)
                entry = w._release_metadata_fetch_blocking(url, timeout=20.0)
                tralbum = (entry or {}).get("tralbum") if entry else None
                if tralbum:
                    return tralbum
                rem2 = int(max(1.0, bandcamp_rate_limit_remaining_sec() or 1.0))
                raise RuntimeError(
                    f"Bandcamp rate-limited — retry in ~{rem2}s (not a Client Challenge)"
                )
        except RuntimeError:
            raise
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------ navigation

    def _navigate(self, url: str) -> None:
        self._nav_t0 = time.perf_counter()
        logger.info("[Native] resolving %s", url[:100])
        self.engine.load(url, track_index=None)

    def _on_release_loaded(self, release: Release) -> None:
        logger.info(
            "[Native] loaded %s - %s (%d tracks, %d playable) in %.0f ms",
            release.artist,
            release.title,
            len(release.tracks),
            sum(t.playable for t in release.tracks),
            (time.perf_counter() - self._nav_t0) * 1000,
        )
        self._apply_volume_from_window()
        if self.view is not None:
            self.view.finish_load(True, self.page_title())

    def _on_load_failed(self, url: str, message: str) -> None:
        logger.warning("[Native] could not load %s: %s", url[:100], message)
        if self.view is not None:
            # Success keeps the window's post-load path (overlay hide, playlist sync) running; playback simply
            # has nothing to play, and the autoplay retry path reports it.
            self.view.finish_load(True)
        self._notify(f"Couldn't load release: {message}")

    def _on_track_finished(self, _index: int) -> None:
        w = self.window
        if getattr(w, "is_loading", False) or getattr(w, "_url_we_are_loading", None):
            return
        try:
            w._handle_track_finished()
        except Exception:
            logger.exception("[Native] track-finished handling failed")

    def _on_error(self, message: str) -> None:
        logger.warning("[Native] %s", message)
        self._notify(message)

    def _notify(self, message: str) -> None:
        w = self.window
        for name in ("show_toast", "_show_toast", "show_status_toast"):
            fn = getattr(w, name, None)
            if callable(fn):
                try:
                    fn(message)
                    return
                except Exception:
                    continue

    # ------------------------------------------------------------------ page-script contract

    def _answer_script(self, script: str) -> Any:
        if script is TRACKLIST_EXTRACT_JS or script == TRACKLIST_EXTRACT_JS:
            return self.tracklist_rows()
        if script is BANDCAMP_COVER_ART_CAROUSEL_JS or script == BANDCAMP_COVER_ART_CAROUSEL_JS:
            return self.cover_url()
        if script is RESTART_SINGLE_TRACK_JS or script == RESTART_SINGLE_TRACK_JS:
            self.restart_track()
            return True
        if script.strip() == "document.title":
            return self.page_title()
        return None

    # ------------------------------------------------------------------ queries

    @property
    def release(self) -> Optional[Release]:
        return self.engine.release

    def tracklist_rows(self) -> Optional[list]:
        rel = self.release
        if rel is None:
            return None
        return [dict(r) for r in rel.ui_tracks]

    def cover_url(self) -> Optional[str]:
        rel = self.release
        return rel.cover_url if rel else None

    def page_title(self) -> str:
        """Bandcamp-style document title (``Name, by Artist | Bandcamp``) for title parsers."""
        rel = self.release
        if rel is None:
            return ""
        name = rel.title or (rel.tracks[0].title if rel.kind == "track" and rel.tracks else "")
        if name and rel.artist:
            return f"{name}, by {rel.artist} | Bandcamp"
        return f"{name or rel.artist} | Bandcamp"

    def page_metadata(self) -> dict:
        """Same shape as ``extract_metadata_from_page`` results."""
        rel = self.release
        if rel is None:
            return {"album": "", "artist": "", "coverArtUrl": ""}
        name = rel.title or (rel.tracks[0].title if rel.kind == "track" and rel.tracks else "")
        return {"album": name, "artist": rel.artist, "coverArtUrl": rel.cover_url or ""}

    def current_track_number(self) -> Optional[int]:
        rel = self.release
        if rel is None or not (0 <= self.engine.index < len(rel.tracks)):
            return None
        return rel.tracks[self.engine.index].number

    def is_playing(self) -> bool:
        return self.engine.is_playing()

    def has_audio(self) -> bool:
        return self.engine.has_source()

    def playback_info(self) -> dict:
        """Same keys as the player widgets' page poll (``_update_playback_state``)."""
        eng = self.engine
        rel = eng.release
        info: dict = {
            "isPlaying": eng.is_playing(),
            "currentTime": eng.position_ms() / 1000.0,
            "duration": eng.duration_ms() / 1000.0,
            "isBuffering": eng.is_buffering(),
        }
        if rel is None:
            return info
        info["artist"] = rel.artist
        if rel.title:
            info["album"] = rel.title
        num = self.current_track_number()
        if num is not None:
            track = rel.tracks[eng.index]
            info["track"] = track.title
            info["trackNumber"] = str(num)
        elif rel.kind == "track" and rel.tracks:
            info["track"] = rel.tracks[0].title
            info["trackNumber"] = "1"
        released = _format_release_date(rel.raw)
        if released:
            info["releaseDate"] = released
        album_info = self.album_info_html()
        if album_info:
            info["albumInfo"] = album_info
        return info

    def album_info_html(self) -> str:
        rel = self.release
        if rel is None:
            return ""
        raw = rel.raw
        current = raw.get("current") if isinstance(raw.get("current"), dict) else {}
        parts = []
        about = _html_block(current.get("about") or raw.get("about"))
        if about:
            parts.append("About\n" + about)
        credits = _html_block(current.get("credits") or raw.get("credits"))
        if credits:
            parts.append("Credits\n" + credits)
        return "\n\n".join(parts)

    def boundary_probe(self) -> dict:
        """Same shape as ``_get_track_boundary_probe_js`` results."""
        rel = self.release
        if rel is None:
            return {}
        nums = rel.playable_numbers()
        cur = self.current_track_number()
        first = nums[0] if nums else None
        last = nums[-1] if nums else None
        return {
            "isSingleUrl": rel.kind == "track",
            "currentTime": self.engine.position_ms() / 1000.0,
            "shuffleMode": 0,
            "atFirst": bool(cur is not None and first is not None and cur <= first),
            "atLast": bool(cur is not None and last is not None and cur >= last),
            "firstNum": first,
            "lastNum": last,
            "currentNum": cur,
            "playableCount": len(nums),
            "hasTracklist": len(rel.tracks) > 1,
        }

    def autoplay_probe(self) -> dict:
        """Same shape as ``_get_autoplay_probe_js`` results (no-playable dialog / stuck-spinner logic)."""
        rel = self.release
        eng = self.engine
        is_track = bool(rel and rel.kind == "track")
        total = len(rel.tracks) if rel else 0
        playable = len(rel.playable_numbers()) if rel else 0
        playing = eng.is_playing()
        loaded = rel is not None
        no_playable = loaded and total > 0 and playable == 0
        return {
            "is_track_page": is_track,
            "total_tracks": total,
            "playable_album_tracks": playable,
            "playing": playing,
            "had_playback": playing or eng.position_ms() > 500,
            "no_album_playable": no_playable,
            "track_unplayable": is_track and no_playable,
            "track_unplayable_confirmed": is_track and no_playable,
            "stream_error": False,
            "has_player_ui": loaded,
            "tralbum_loaded": loaded,
            "tralbum_stream_count": playable,
            "page_data_pending": not loaded and eng.is_resolving(),
            "no_playable_flag": no_playable,
            "duration_placeholder": False,
            "purchase_only_duration": False,
            "probe_error": False,
        }

    def finish_poll(self) -> dict:
        return {
            "track_finished": False,
            "album_finished": False,
            "previous_album": False,
            "super_shuffle_session_back": False,
            "audio_paused": self.has_audio() and not self.is_playing(),
        }

    # ------------------------------------------------------------------ commands

    def play_track_number(self, number: Optional[int]) -> bool:
        rel = self.release
        if rel is None:
            return False
        idx = rel.index_for_number(int(number)) if number else rel.first_playable(0, 1)
        if idx < 0:
            return False
        self._apply_volume_from_window()
        return self.engine.play_track(idx)

    def play_track_index(self, index: int) -> bool:
        self._apply_volume_from_window()
        return self.engine.play_track(int(index))

    def restart_track(self) -> None:
        if self.engine.has_source():
            self.engine.seek_ms(0)
            self.engine.play()
        elif self.release:
            self.play_track_number(self.current_track_number() or None)

    def skip(self, direction: str) -> None:
        if direction == "next":
            self.engine.next_track()
        else:
            self.engine.previous_track(restart_threshold_ms=1500)

    def toggle(self) -> None:
        if self.engine.has_source():
            self.engine.toggle()
        else:
            self.play_track_number(self.current_track_number() or None)

    def pause(self) -> None:
        self.engine.pause()

    def seek_fraction(self, fraction: float) -> None:
        dur = self.engine.duration_ms()
        if dur > 0:
            self.engine.seek_ms(int(max(0.0, min(1.0, float(fraction))) * dur))

    def seek_seconds(self, seconds: float) -> None:
        self.engine.seek_ms(int(max(0.0, float(seconds)) * 1000))

    def _apply_volume_from_window(self) -> None:
        try:
            self.engine.set_volume(self.window._volume_level_clamped_float())
        except Exception:
            pass

    def apply_volume(self) -> None:
        self._apply_volume_from_window()

    def audio_snapshot(self, n_freq: int = 64, n_time: int = 128) -> dict:
        return self.engine.audio_snapshot(n_freq, n_time)
