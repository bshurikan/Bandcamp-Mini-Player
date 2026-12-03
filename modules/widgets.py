"""Reusable UI widgets: overlays, delegates, TrackInfoPopup, VolumeSlider, cover/zoom, TrackChangeNotification. Requires PySide6."""
import hashlib
import html
import logging
import math
import random
import re
import sys
import time
import unicodedata
from pathlib import Path

from PySide6.QtCore import (
    Qt, QTimer, QSize, QPoint, QPointF, QRect, QRectF, QPropertyAnimation, QEasingCurve,
    QElapsedTimer, Property, Signal, QEvent, QUrl, QObject, QAbstractAnimation,
)
from PySide6.QtGui import (
    QColor, QPainter, QBrush, QPen, QPainterPath, QConicalGradient, QPixmap, QImage, QFont, QFontMetrics, QTextCharFormat, QTextCursor,
    QDesktopServices, QMouseEvent, QContextMenuEvent, QWheelEvent, QCursor, QEnterEvent, QKeyEvent, QFocusEvent,
    QKeySequence, QShortcut, QAction,
)
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTextEdit, QTextBrowser, QFrame, QSizePolicy,
    QStyledItemDelegate, QStyleOptionViewItem, QStyleOptionButton, QStyle, QSlider, QApplication,
    QScrollArea, QScrollBar, QGraphicsOpacityEffect, QSizeGrip, QToolTip, QMenu, QTabWidget, QStackedWidget, QListWidget,
)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest, QNetworkReply

from modules.icons import get_icon, set_icon_safe, HAS_QT_AWESOME, paint_icon_centered
from modules.theme_opengl import (
    _get_palette_from_widget,
    _get_palette_for_delegate,
    _resolve_popup_parent_and_palette,
    idle_now_playing_outline_pen_qcolor,
    theme_menu_stylesheet,
)
from modules.utils import (
    _normalize_album_display_text,
    _sanitize_track_button_text,
    _hex_luminance,
    _lighten_hex,
    _darken_hex,
    _mix_hex_linear,
    _themed_panel_outline,
    ensure_volume_slider_track_contrast,
    progress_bar_groove_background,
)
from modules.title_marquee import (
    paint_elided_or_marquee_title,
    marquee_host_widget,
    should_suppress_truncation_tooltip,
)

try:
    from modules.themes import DARK_THEME
except ImportError:
    DARK_THEME = {}

logger = logging.getLogger(__name__)


def _normalize_artist_bio_text(bio_text):
    """Normalize Bandcamp artist bio HTML to plain text with newlines preserved for paragraph breaks.
    Converts <br>, <br/>, lightweightBreak span to newlines before stripping tags, so output matches
    the website (e.g. '2018).\\n\\nShe enjoys' instead of '2018).She enjoys'). Collapses whitespace
    between the ellipsis and bcTruncateMore so HTML-source newlines don't become a break ('in\\n piano')."""
    if not bio_text or not str(bio_text).strip():
        return ""
    import html as html_module
    text = html_module.unescape(bio_text)
    # Remove Bandcamp truncation ellipsis span (mid-text "...")
    text = re.sub(
        r'<span[^>]*\bclass="[^"]*bcTruncateEllipsis[^"]*"[^>]*>\s*(?:\.\.\.|…)\s*</span>',
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # Collapse whitespace (including HTML-source newline) between ellipsis and bcTruncateMore so
    # "She is doctor in\n    <span class=bcTruncateMore>..." → "She is doctor in <span...", no stray break
    text = re.sub(
        r"\s+(?=<span[^>]*\bclass=(?:\"[^\"]*|'[^']*)bcTruncateMore)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # Convert line/paragraph breaks to newlines before stripping other tags
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(
        r'<span[^>]*\bclass="[^"]*lightweightBreak[^"]*"[^>]*>\s*</span>',
        "\n",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(r"<[^>]+>", "", text)
    # Collapse single newlines that are mid-sentence (between two letters) so "in \n piano" → "in piano";
    # leave \n\n (paragraph) intact (e.g. "2018).\n\nShe" - the ) before \n is not a letter so we don't collapse)
    text = re.sub(r"(?<=[a-zA-Z])\s*\n\s*(?=[a-zA-Z])", " ", text)
    # Preserve paragraph breaks: normalize multiple newlines to double newline; collapse horizontal space only
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    text = re.sub(r" +", " ", text)
    text = text.strip()
    # Remove Bandcamp "... more" / "more" from end
    text = re.sub(r"\s*(?:\.\.\.|…)\s*more\s+more\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*(?:\.\.\.|…)\s*more\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+more\s*$", "", text, flags=re.IGNORECASE)
    return text.strip()


# Gap between a section header (title, About, Credits) and the line(s) directly below it.
_ALBUM_INFO_HEADER_GAP_BELOW = "6px"


def _album_info_section_header_html(label: str, header_color: str, *, inner_is_html: bool = False) -> str:
    """Shared header style for album title and About/Credits section titles."""
    inner = label if inner_is_html else html.escape(label)
    return (
        f'<div style="font-size: 14px; font-weight: bold; margin: 0 0 {_ALBUM_INFO_HEADER_GAP_BELOW} 0; '
        f'padding: 0; color: {header_color}; line-height: 1.3;">'
        f"{inner}</div>"
    )


def _build_album_tab_header_html(title, artist, release_date, header_color, text_secondary):
    """HTML block for album title / byline / release date above the Buy link in Album Info."""
    chunks = []
    if title:
        chunks.append(_album_info_section_header_html(title, header_color))
    subparts = []
    if artist:
        subparts.append(f"by {html.escape(artist)}")
    if release_date:
        subparts.append(html.escape(release_date))
    if subparts:
        chunks.append(
            f'<div style="margin: 0 0 10px 0; padding: 0; font-size: 11px; color: {text_secondary}; '
            f'line-height: 1.4;">{" · ".join(subparts)}</div>'
        )
    elif title:
        chunks.append('<div style="margin: 0 0 10px 0; height: 0;"></div>')
    return "".join(chunks)


def _track_info_display_title(raw) -> str | None:
    """Normalize a track title for the Track Info popup header."""
    if not raw or not isinstance(raw, str):
        return None
    clean = _sanitize_track_button_text(raw.strip()) or raw.strip()
    return clean or None


def track_name_from_tracklist_item_data(track_data) -> str | None:
    """Per-row track title for the Track Info popup header."""
    if not track_data or not isinstance(track_data, dict):
        return None
    return _track_info_display_title(
        track_data.get("fullTitle") or track_data.get("full_title")
    )


def _build_track_info_html(formatted_text, track_name, link_map, header_color, link_color):
    """Track Info body: optional track-name header + metadata (same formatter as album About/Credits)."""
    header_html = ""
    display = _track_info_display_title(track_name)
    if display:
        header_html = _album_info_section_header_html(display, header_color)
    body = _format_album_info_html(formatted_text, link_map, header_color, link_color)
    return f'<html><body style="font-size: 11px; margin: 0; padding: 0;">{header_html}{body}</body></html>'


def _format_album_info_html(formatted_text, link_map, header_color, link_color):
    """Build HTML for album info from formatted text and link_map. Same logic as TrackInfoPopup._set_content_from_formatted (headers, link restoration, URL detection, paragraph spacing). Returns HTML string for setHtml."""
    if not formatted_text or not str(formatted_text).strip():
        return ""
    text = html.unescape(formatted_text)
    text = text.replace("&nbsp;", " ").replace("&nbsp", " ")
    text = text.replace("\\n", "\n")
    url_pattern = re.compile(
        r"https?://(?:[-\w.])+(?:[:\d]+)?(?:/(?:[\w/_.])*)?(?:\?(?:[\w&=%.])*)?(?:#(?:[\w.])*)?",
        re.IGNORECASE,
    )
    url_no_protocol_pattern = re.compile(
        r'\b(?:www\.)?[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.(?:[a-zA-Z]{2,})(?:/[^\s<>"]*)?\b',
        re.IGNORECASE,
    )

    def is_inside_link(txt, pos):
        for m in re.finditer(r"<a[^>]*>.*?</a>", txt, re.IGNORECASE | re.DOTALL):
            if m.start() <= pos < m.end():
                return True
        return False

    lines = text.split("\n")
    html_lines = []
    prev_line_was_content = False
    i = 0
    link_map = link_map or {}
    while i < len(lines):
        line = lines[i].strip()
        line_lower = line.lower()
        if line and (line_lower == "about" or line_lower == "credits"):
            header_text = line
            if i + 1 < len(lines) and lines[i + 1].strip():
                next_line = lines[i + 1].strip()
                next_lower = next_line.lower()
                if not (next_lower == "about" or next_lower == "credits"):
                    if len(next_line) < 60 and (
                        any(c.isdigit() for c in next_line)
                        or "released" in next_lower
                        or not any(c.islower() for c in next_line if c.isalpha())
                    ):
                        header_text += "<br>" + next_line
                        i += 1
            html_lines.append(
                _album_info_section_header_html(header_text, header_color, inner_is_html=True)
            )
            prev_line_was_content = True
        elif line:
            processed_line = line
            sorted_links = sorted(link_map.items(), key=lambda x: len(x[0]), reverse=True)
            for link_text, link_url in sorted_links:
                normalized_link_text = re.sub(r"\s+", " ", link_text.strip())
                pattern = re.escape(normalized_link_text).replace(r"\ ", r"\s+")
                matches = list(re.finditer(pattern, processed_line, re.IGNORECASE))
                for match in reversed(matches):
                    if not is_inside_link(processed_line, match.start()):
                        matched_text = match.group(0)
                        link_html = f'<a href="{link_url}" style="color: {link_color}; text-decoration: underline;">{matched_text}</a>'
                        processed_line = processed_line[: match.start()] + link_html + processed_line[match.end() :]
                        break
            for match in reversed(list(url_no_protocol_pattern.finditer(processed_line))):
                url_text = match.group(0)
                if not is_inside_link(processed_line, match.start()):
                    if "." in url_text and len(url_text) > 4:
                        full_url = url_text if url_text.startswith("http") else "https://" + url_text
                        link_html = f'<a href="{full_url}" style="color: {link_color}; text-decoration: underline;">{url_text}</a>'
                        processed_line = processed_line[: match.start()] + link_html + processed_line[match.end() :]
            for url in url_pattern.findall(processed_line):
                url_pos = processed_line.find(url)
                if url_pos != -1 and not is_inside_link(processed_line, url_pos):
                    link_html = f'<a href="{url}" style="color: {link_color}; text-decoration: underline;">{url}</a>'
                    processed_line = processed_line[:url_pos] + link_html + processed_line[url_pos + len(url) :]
            link_positions = []
            for m in re.finditer(r"<a[^>]*>.*?</a>", processed_line, re.IGNORECASE | re.DOTALL):
                link_positions.append((m.start(), m.end()))
            escaped_parts = []
            last_pos = 0
            for start, end in link_positions:
                if start > last_pos:
                    seg = processed_line[last_pos:start]
                    escaped_parts.append(seg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
                escaped_parts.append(processed_line[start:end])
                last_pos = end
            if last_pos < len(processed_line):
                seg = processed_line[last_pos:]
                escaped_parts.append(seg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
            escaped_line = "".join(escaped_parts) if escaped_parts else processed_line
            is_end_of_paragraph = False
            if i + 1 < len(lines) and not lines[i + 1].strip():
                is_end_of_paragraph = True
            margin_bottom = "10px" if is_end_of_paragraph else "4px"
            html_lines.append(f'<div style="margin-bottom: {margin_bottom};">{escaped_line}</div>')
            prev_line_was_content = True
        else:
            if prev_line_was_content:
                html_lines.append('<div style="margin-bottom: 6px; height: 1px;"> </div>')
            prev_line_was_content = False
        i += 1
    joined = "".join(html_lines)
    return f'<div style="margin: 0px; padding: 0px; line-height: 1.4;">{joined}</div>'


def _supported_by_html_to_simple_list(html_content):
    """Parse Bandcamp supported-by HTML and return simple HTML: usernames only for non-comment,
    username + comment for comment entries. No images. Works with mobile (#supporters) and desktop (.collected-by) markup."""
    if not html_content or not str(html_content).strip():
        return ""
    raw = str(html_content).strip()
    comments = []   # list of (username, comment_text, profile_url or None)
    names_only = []  # list of (username, profile_url or None)
    base_url = "https://bandcamp.com/"

    def clean(text):
        if not text:
            return ""
        text = re.sub(r"<[^>]+>", "", text)
        text = html.unescape(text).replace("&nbsp;", " ").strip()
        return re.sub(r"\s+", " ", text).strip()

    def _normalize_profile_url(href):
        if not href:
            return None
        href = html.unescape(str(href).strip())
        m = re.match(r"(https?://(?:www\.)?bandcamp\.com/[^\"'\s?#]+)", href, re.IGNORECASE)
        if m:
            return m.group(1)
        return href if href.startswith("http") else None

    def _build_profile_url_lookup(source):
        """Map display names and slugs to profile URLs from fan links (incl. avatar img alt)."""
        lookup = {}
        for m in re.finditer(
            r'<a\s+[^>]*href=["\'](https?://(?:www\.)?bandcamp\.com/([^"/?\s\'"]+)[^"\']*)["\'][^>]*>([\s\S]*?)</a>',
            source,
            re.IGNORECASE,
        ):
            url = _normalize_profile_url(m.group(1))
            if not url:
                continue
            slug = clean(m.group(2))
            if slug:
                lookup[slug.lower()] = url
            inner = m.group(3) or ""
            text_name = clean(re.sub(r"<img[^>]*>", "", inner))
            if text_name:
                lookup[text_name.lower()] = url
            alt_m = re.search(r'alt=["\']([^"\']+)["\']', inner, re.IGNORECASE)
            if alt_m:
                alt_name = clean(alt_m.group(1))
                if alt_name and "thumbnail" not in alt_name.lower():
                    lookup[alt_name.lower()] = url
        return lookup

    def _enclosing_supporter_block(source, pos):
        """Return the nearest comment/writing block around pos (avatar link often lives here)."""
        for cls in ("comment", "writing"):
            marker = f'<div class="{cls}'
            start = source.lower().rfind(marker, 0, pos)
            if start >= 0:
                end = source.find("</div></div>", pos)
                if end < 0:
                    end = min(len(source), start + 2500)
                else:
                    end += len("</div></div>")
                return source[start:end]
        return source[max(0, pos - 800): min(len(source), pos + 800)]

    profile_lookup = _build_profile_url_lookup(raw)

    def _resolve_profile_url(name, block_hint=""):
        if not name:
            return None
        key = name.lower()
        if key in profile_lookup:
            return profile_lookup[key]
        if block_hint:
            matches = list(
                re.finditer(
                    r'href=["\'](https?://(?:www\.)?bandcamp\.com/[^"\']+)["\']',
                    block_hint,
                    re.IGNORECASE,
                )
            )
            if matches:
                return _normalize_profile_url(matches[-1].group(1))
        return None

    # Mobile: .comment with span.text containing <strong>Name</strong> and comment.
    # Profile link is usually in the same block (avatar <a href="...bandcamp.com/username"> before span.text).
    for m in re.finditer(
        r'<span\s+class="text">\s*<strong>([^<]*)</strong>\s*([\s\S]*?)</span>',
        raw, re.IGNORECASE
    ):
        name = clean(m.group(1))
        rest = clean(m.group(2))
        if name:
            block = _enclosing_supporter_block(raw, m.start())
            url = _resolve_profile_url(name, block)
            comments.append((name, rest, url))

    # Mobile: .comment - alternative: strong then rest of div
    if not comments:
        for m in re.finditer(r'<strong>([^<]+)</strong>\s*([\s\S]*?)(?=</div>\s*</div>|$)', raw):
            name = clean(m.group(1))
            rest = clean(m.group(2))
            if name and "comment" in raw[max(0, m.start() - 200):m.start()].lower():
                block = _enclosing_supporter_block(raw, m.start())
                comments.append((name, rest, _resolve_profile_url(name, block)))

    # Mobile: span.text with linked name (no strong wrapper)
    for m in re.finditer(
        r'<span\s+class="text">\s*<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>([^<]+)</a>\s*([\s\S]*?)</span>',
        raw,
        re.IGNORECASE,
    ):
        url = _normalize_profile_url(m.group(1))
        name = clean(m.group(2))
        rest = clean(m.group(3))
        if name and not any(c[0].lower() == name.lower() for c in comments):
            comments.append((name, rest, url or _resolve_profile_url(name)))

    # Mobile: .thumbs a href="https://bandcamp.com/USERNAME" or img alt="USERNAME"
    # Use case-insensitive dedup: same person can appear as slug (cyanstrawberry) and display name (CyanStrawberry); keep the one with URL.
    def _name_seen(name, lst):
        return any(n[0].lower() == (name or "").lower() for n in lst)
    for m in re.finditer(r'<a\s+[^>]*href=["\']https?://(?:www\.)?bandcamp\.com/([^"/?\s\'"]+)(?:\?[^"\']*)?["\'][^>]*>', raw, re.IGNORECASE):
        uname = clean(m.group(1))
        if uname and not _name_seen(uname, names_only):
            names_only.append((uname, base_url + uname))
    for m in re.finditer(r'<img[^>]*\salt=["\']([^"\']+)["\']', raw, re.IGNORECASE):
        alt = clean(m.group(1))
        if alt and "thumbnail" not in alt.lower() and not _name_seen(alt, names_only):
            names_only.append((alt, profile_lookup.get(alt.lower())))

    # Desktop: .writing - a.name (inside .text div) with comment text after the </a> until </div>
    for m in re.finditer(
        r'<a\s+class="name[^"]*"[^>]*href=["\']([^"\']+)["\'][^>]*>([^<]+)</a>',
        raw, re.IGNORECASE
    ):
        url = _normalize_profile_url(m.group(1).strip())
        name = clean(m.group(2))
        if name and not any(c[0].lower() == name.lower() for c in comments):
            rest = ""
            tail = raw[m.end():m.end() + 1200]
            # On desktop the .text div wraps the link and comment: <div class="text"><a class="name">User</a> comment...</div>
            # So tail is the content after </a>; comment runs until the closing </div> of .text
            tx = re.search(r'^([\s\S]*?)</div>', tail)
            if tx:
                rest = clean(tx.group(1))
            if rest:
                comments.append((name, rest, url or _resolve_profile_url(name)))
                if not _name_seen(name, names_only):
                    names_only.append((name, url))
            else:
                if not _name_seen(name, names_only):
                    names_only.append((name, url))

    # Desktop: .no-writing a.fan.pic href
    for m in re.finditer(
        r'<a\s+class="[^"]*fan[^"]*pic[^"]*"[^>]*href=["\']https?://(?:www\.)?bandcamp\.com/([^"/?\s\'"]+)(?:\?[^"\']*)?["\']',
        raw, re.IGNORECASE
    ):
        uname = clean(m.group(1))
        if uname and not _name_seen(uname, names_only):
            names_only.append((uname, base_url + uname))

    # Fill missing comment profile URLs from lookup / supported-by names list
    resolved_comments = []
    for name, comment, url in comments:
        if not url:
            url = _resolve_profile_url(name)
        if not url:
            for n, u in names_only:
                if u and n.lower() == name.lower():
                    url = u
                    break
        resolved_comments.append((name, comment, url))
    comments = resolved_comments

    # Build simple HTML: no images, nice list
    lines = []
    if comments:
        lines.append('<p class="support-header"><strong>Supporter Comments:</strong></p>')
        for name, comment, url in comments:
            if url:
                lines.append(f'<p><a href="{html.escape(url)}">{html.escape(name)}</a><br>{html.escape(comment)}</p>')
            else:
                lines.append(f'<p><strong>{html.escape(name)}</strong><br>{html.escape(comment)}</p>')
    # Supported by: all supporters (commenters + thumb-only), with url when available
    names_only_dedup = [(n, u) for n, u in names_only if u]
    if names_only_dedup:
        lines.append('<p class="support-header"><strong>Supported by:</strong></p>')
        parts = []
        for name, url in names_only_dedup:
            if url:
                parts.append(f'<a href="{url}">{html.escape(name)}</a>')
            else:
                parts.append(html.escape(name))
        lines.append("<p>" + ", ".join(parts) + "</p>")
    if not lines:
        return ""
    return "\n".join(lines)


def _hex_to_qcolor(hex_str):
    """Convert #RRGGBB to QColor. Returns default grey if invalid."""
    if not hex_str or len(hex_str) < 6:
        return QColor(21, 21, 21)
    hex_str = hex_str.lstrip("#")[:6]
    try:
        r = int(hex_str[0:2], 16)
        g = int(hex_str[2:4], 16)
        b = int(hex_str[4:6], 16)
        return QColor(r, g, b)
    except ValueError:
        return QColor(21, 21, 21)


# Startup-only loading messages (cycle above the spinner, Discord-style)
# ASCII ellipsis ("...") — avoids UTF-8 tip mojibake on Windows stdin IPC / locale decode.
LOADING_OVERLAY_TIPS = [
    "Tuning guitars...",
    "Flipping the vinyl...",
    "Rewinding cassette...",
    "Firing up the amp...",
    "Warming up the tubes...",
    "Initializing vibes...",
    "Skipping the algorithm...",
    "Cueing the good stuff...",
    "Dropping the needle...",
    "Balancing levels...",
    "Checking the liner notes...",
    "Untangling the headphones...",
    "Dusting off the speakers...",
    "Loading the B-side...",
    "Threading the tape...",
    "Finding the groove...",
    "Mic check 1-2...",
    "Turning it to 11...",
    "Exporting from the DAW...",
    "Cranking the phonograph...",
    "Adding more cowbell...",
    "Llama's doing great, thanks for asking...",
    "I get knocked down, but I get up again...",
    "Look there's a lion, oh my god...",
    "Never gonna give you up...",
    "Is this the real life?...",
]

LOADING_OVERLAY_STATUS_LOADING = "Loading..."
LOADING_OVERLAY_STATUS_STARTUP = "Starting Up..."
LOADING_OVERLAY_STATUS_SHUTDOWN = "Shutting Down..."


class AnimatedLoadingOverlay(QWidget):
    """Animated loading overlay with spinning loader and pulsing text. Uses fixed default colors (not theme-aware).
    When startup tips are enabled, shuffles LOADING_OVERLAY_TIPS once per show and cycles linearly (no immediate repeats)."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        # Startup tips: show cycling message above spinner (only when set_show_tips(True), e.g. at startup)
        # Reuse a single timer (start/stop only) to avoid adding timer handle churn that can contribute to WM handle exhaustion
        self._show_tips = False
        self._tip_slot_reserved = False  # reserve vertical slot to prevent first-tip layout shift
        self._loading_tip_message = None
        self._tips_shuffled = None  # copy of LOADING_OVERLAY_TIPS shuffled once per tip session
        self._tips_pos = 0  # next index in _tips_shuffled (wraps)
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(False)
        self._tip_timer.timeout.connect(self._pick_next_tip)
        # Set widget to be opaque
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        # Do not force WA_NativeWindow — a separate HWND here can keep eating hits after hide.
        # Note: We don't use WA_AlwaysStackOnTop so playlist can be raised above overlay
        # Stacking order will be controlled via raise_() calls
        # Enable mouse tracking to intercept all mouse events
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        # Fixed default colors (not theme-aware)
        self._overlay_bg = QColor(21, 21, 21)
        self._overlay_accent = QColor(29, 160, 195)  # #1da0c3 Bandcamp aqua
        self._overlay_text = QColor(220, 220, 220)
        self.setStyleSheet("""
            QWidget {
                background-color: rgb(21, 21, 21);
            }
        """)
        
        # Load Bandcamp logo (original PNG)
        logo_path = Path(__file__).resolve().parent.parent / "Logo" / "bandcamp-button-circle-line-aqua-128.png"
        if logo_path.exists():
            self.logo_pixmap = QPixmap(str(logo_path))
            # Scale logo to ~50px to fit nicely inside the spinner (which is 60px diameter)
            self.logo_pixmap = self.logo_pixmap.scaled(50, 50, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        else:
            self.logo_pixmap = None
        # Animation properties (use private attributes for Property)
        self._rotation_angle = 0
        self._pulse_opacity = 1.0
        # Wall-clock driven motion + a repaint timer: QPropertyAnimation stalls when the main thread
        # is busy (theme QSS, WebEngine, repaints). Time-based values stay correct whenever we paint.
        self._anim_clock = QElapsedTimer()
        self._repaint_driver = QTimer(self)
        self._repaint_driver.setInterval(16)
        self._repaint_driver.setTimerType(Qt.TimerType.PreciseTimer)
        self._repaint_driver.timeout.connect(self.update)
        self._startup_animation_profile = False
        self._defer_repaint_until_fade = False
        self._status_text = LOADING_OVERLAY_STATUS_LOADING
        # When True, off-process spinner owns logo/arc/status/dots/tips; this widget paints black only.
        self._offprocess_chrome = False
        
        # Legacy QPropertyAnimation objects: kept so PlayerWindow recovery can call .stop();
        # spin/pulse are driven by _advance_anim_from_clock() instead of starting these.
        self.rotation_animation = QPropertyAnimation(self, b"rotation_angle")
        self.rotation_animation.setDuration(1500)
        self.rotation_animation.setStartValue(360)
        self.rotation_animation.setEndValue(0)
        self.rotation_animation.setLoopCount(-1)
        self.rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)
        
        self.pulse_animation = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation.setDuration(1500)
        self.pulse_animation.setStartValue(0.4)
        self.pulse_animation.setEndValue(1.0)
        self.pulse_animation.setLoopCount(1)
        self.pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        self.pulse_animation_reverse = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation_reverse.setDuration(1500)
        self.pulse_animation_reverse.setStartValue(1.0)
        self.pulse_animation_reverse.setEndValue(0.4)
        self.pulse_animation_reverse.setLoopCount(1)
        self.pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        self.pulse_animation.finished.connect(self.pulse_animation_reverse.start)
        self.pulse_animation_reverse.finished.connect(self.pulse_animation.start)
    
    def get_rotation_angle(self):
        return self._rotation_angle
    
    def set_rotation_angle(self, value):
        self._rotation_angle = value
        self.update()
    
    def get_pulse_opacity(self):
        return self._pulse_opacity
    
    def set_pulse_opacity(self, value):
        self._pulse_opacity = value
        self.update()
    
    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)
    
    def _advance_anim_from_clock(self):
        """Set spin angle and text pulse from elapsed time (smooth even if timer events bunch up)."""
        if not self._anim_clock.isValid():
            return
        elapsed = self._anim_clock.elapsed()
        # Same period and direction as the old rotation animation: 360° → 0° every 1.5s
        t = (elapsed % 1500) / 1500.0
        self._rotation_angle = 360.0 - t * 360.0
        # ~0.4–1.0 over 3s (matches prior forward+reverse pulse length)
        self._pulse_opacity = 0.7 + 0.3 * math.sin(2.0 * math.pi * elapsed / 3000.0)
    
    def set_offprocess_chrome(self, enabled: bool) -> None:
        """When enabled, skip in-process spinner paint/repaint (off-process child owns chrome)."""
        enabled = bool(enabled)
        if enabled == getattr(self, "_offprocess_chrome", False):
            if enabled and self._repaint_driver.isActive():
                self._repaint_driver.stop()
            return
        self._offprocess_chrome = enabled
        if enabled:
            self._repaint_driver.stop()
            # Tips cycle in the child process; stop local tip timer to avoid useless work.
            self._stop_tip_timer()
            self.update()  # one black fill
            return
        # Restoring in-process chrome while still visible
        if self.isVisible() and not getattr(self, "_defer_repaint_until_fade", False):
            if not self._anim_clock.isValid():
                self._anim_clock.start()
            if not self._repaint_driver.isActive():
                self._repaint_driver.start()
            if self._show_tips and not self._tip_timer.isActive():
                self._start_tip_timer()
            self.update()

    def set_status_text(self, text: str | None = None):
        """Override pulsing status line below spinner (default: Loading...). Pass None to reset."""
        self._status_text = text if text else LOADING_OVERLAY_STATUS_LOADING
        if getattr(self, "_offprocess_chrome", False):
            parent_win = self.window()
            host = getattr(parent_win, "_overlay_spinner", None) if parent_win else None
            if host is not None:
                try:
                    host.set_status(self._status_text, tips=bool(self._show_tips), tip=self._loading_tip_message)
                except Exception:
                    pass
            return
        self.update()

    def set_show_tips(self, show: bool):
        """Enable/disable startup tips (cycling messages above the spinner). Call True only for initial load."""
        self._show_tips = bool(show)
        if not show:
            self._stop_tip_timer()
            self._loading_tip_message = None
            self._tips_shuffled = None
            self._tips_pos = 0
            self._tip_slot_reserved = False
            parent_win = self.window()
            if not (parent_win and getattr(parent_win, "_shutdown_overlay_showing", False)):
                self._status_text = LOADING_OVERLAY_STATUS_LOADING
            if not getattr(self, "_offprocess_chrome", False):
                self.update()
            return
        self._status_text = LOADING_OVERLAY_STATUS_STARTUP
        self._tip_slot_reserved = True
        # Prepare first tip immediately so first paint is stable (no late tip pop-in).
        self._ensure_tip_session_initialized()
        if getattr(self, "_offprocess_chrome", False):
            # Child owns tip cycling; seed tip text for initial IPC only.
            return
        if self.isVisible():
            self._start_tip_timer()
        else:
            self.update()
    
    def _pick_next_tip(self):
        if not self._tips_shuffled:
            return
        n = len(self._tips_shuffled)
        self._loading_tip_message = self._tips_shuffled[self._tips_pos % n]
        self._tips_pos = (self._tips_pos + 1) % n
        if getattr(self, "_offprocess_chrome", False):
            return
        self.update()

    def _ensure_tip_session_initialized(self):
        """Seed tip shuffle and first message before or during show."""
        if not self._show_tips or not LOADING_OVERLAY_TIPS:
            return
        if not self._tips_shuffled:
            self._tips_shuffled = list(LOADING_OVERLAY_TIPS)
            random.shuffle(self._tips_shuffled)
            self._tips_pos = 0
        if not self._loading_tip_message:
            self._pick_next_tip()

    def _start_tip_timer(self):
        if not self._show_tips or not LOADING_OVERLAY_TIPS:
            return
        self._ensure_tip_session_initialized()
        if not self._tip_timer.isActive():
            self._tip_timer.start(3000)  # one message every 3 seconds (reuses single timer)

    def _stop_tip_timer(self):
        try:
            self._tip_timer.stop()
        except Exception:
            pass
    
    def set_startup_animation_profile(self, enabled: bool, *, defer_repaint: bool = False) -> None:
        """Lighter repaint scheduling during startup (30fps, coarse timer). Optional defer until window fade-in."""
        self._startup_animation_profile = bool(enabled)
        self._defer_repaint_until_fade = bool(defer_repaint and enabled)
        if enabled:
            self._repaint_driver.setInterval(33)
            self._repaint_driver.setTimerType(Qt.TimerType.CoarseTimer)
        else:
            self._defer_repaint_until_fade = False
            self._repaint_driver.setInterval(16)
            self._repaint_driver.setTimerType(Qt.TimerType.PreciseTimer)

    def begin_spinner_animation(self, *, tips: bool = False) -> None:
        """Start overlay spinner repaints. Tips off by default (login handoff, etc.).

        Prefer PlayerWindow._show_overlay_spinner_chrome so off-process chrome can take over;
        this remains the in-process fallback path.
        """
        if not self.isVisible():
            return
        self._defer_repaint_until_fade = False
        if tips:
            self.set_show_tips(True)
        else:
            self.set_show_tips(False)
        if getattr(self, "_offprocess_chrome", False):
            self.update()
            return
        if not self._anim_clock.isValid():
            self._anim_clock.start()
        if not self._repaint_driver.isActive():
            self._repaint_driver.start()
        self.update()

    def begin_startup_visible_animation(self) -> None:
        """Start spinner when the main window becomes visible (deferred from showEvent during startup)."""
        if not self.isVisible():
            return
        self._defer_repaint_until_fade = False
        parent_win = self.window()
        use_tips = False
        if parent_win and getattr(parent_win, "is_loading", False):
            if (
                getattr(self, "_show_tips", False)
                or getattr(self, "_tip_slot_reserved", False)
                or getattr(parent_win, "_startup_scheduler_active", False)
            ):
                use_tips = True
        if parent_win is not None and hasattr(parent_win, "_show_overlay_spinner_chrome"):
            try:
                parent_win._show_overlay_spinner_chrome(tips=use_tips)
                return
            except Exception:
                pass
        self.begin_spinner_animation(tips=use_tips)
        if use_tips and not self._tip_timer.isActive() and not getattr(self, "_offprocess_chrome", False):
            self._start_tip_timer()

    def apply_theme(self, palette=None):
        """No-op: overlay uses fixed default colors and is not theme-aware."""
        pass
    
    def showEvent(self, event):
        """Start animations when shown. If startup tips enabled, start cycling messages."""
        super().showEvent(event)
        self.rotation_animation.stop()
        self.pulse_animation.stop()
        self.pulse_animation_reverse.stop()
        self._anim_clock.start()
        if getattr(self, "_defer_repaint_until_fade", False):
            if self._show_tips:
                self._ensure_tip_session_initialized()
            return
        if getattr(self, "_offprocess_chrome", False):
            self.update()
            return
        self._repaint_driver.start()
        self.update()
        if self._show_tips and not self._tip_timer.isActive():
            self._start_tip_timer()
    
    def hideEvent(self, event):
        """Stop animations when hidden. Tips are off until next set_show_tips(True) (e.g. startup)."""
        super().hideEvent(event)
        self._repaint_driver.stop()
        self._offprocess_chrome = False
        self._defer_repaint_until_fade = False
        parent_win = self.window()
        if parent_win is not None and hasattr(parent_win, "_hide_overlay_spinner_chrome"):
            try:
                parent_win._hide_overlay_spinner_chrome()
            except Exception:
                pass
        keep_startup_tips = bool(
            parent_win
            and getattr(parent_win, "is_loading", False)
            and getattr(self, "_show_tips", False)
        )
        if keep_startup_tips:
            self._stop_tip_timer()
            return
        self.set_startup_animation_profile(False)
        self._show_tips = False
        self._tip_slot_reserved = False
        self._stop_tip_timer()
        self._loading_tip_message = None
        self._tips_shuffled = None
        self._tips_pos = 0
        parent_win = self.window()
        if not (parent_win and getattr(parent_win, "_shutdown_overlay_showing", False)):
            self._status_text = LOADING_OVERLAY_STATUS_LOADING
        self.rotation_animation.stop()
        self.pulse_animation.stop()
        self.pulse_animation_reverse.stop()
    
    def contextMenuEvent(self, event):
        """Prevent right-click context menu during loading overlay"""
        # Block all context menu events on the loading overlay
        event.accept()
    
    def mousePressEvent(self, event):
        """Block all mouse press events during loading overlay"""
        event.accept()
    
    def mouseReleaseEvent(self, event):
        """Block all mouse release events during loading overlay"""
        event.accept()
    
    def mouseMoveEvent(self, event):
        """Block all mouse move events during loading overlay"""
        event.accept()
    
    def paintEvent(self, event):
        """Custom paint event for animated loader (or black cover only when off-process chrome is live)."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        # Fill the entire background with theme color
        painter.fillRect(self.rect(), self._overlay_bg)

        if getattr(self, "_offprocess_chrome", False):
            # Off-process spinner paints logo/arc/status/dots/tips; cover stays black here.
            return

        self._advance_anim_from_clock()
        
        # Get center of widget (spinner and logo share this center)
        center_x = self.width() / 2
        center_y = self.height() / 2
        # Keep spinner position fixed regardless of tip state/session.
        # Tips render in their own area above, so first tip appearance cannot move the spinner.
        spinner_center_y = center_y - 20
        
        loader_radius = 30
        loader_width = 4
        
        # Draw Bandcamp logo (original PNG, no mask or tint)
        if self.logo_pixmap and not self.logo_pixmap.isNull():
            logo_size = self.logo_pixmap.size()
            logo_x = int(center_x - logo_size.width() / 2)
            logo_y = int(spinner_center_y - logo_size.height() / 2)
            painter.drawPixmap(logo_x, logo_y, self.logo_pixmap)
        
        # Draw spinning circle loader on top of the logo
        pen = QPen()
        pen.setWidth(loader_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        acc = self._overlay_accent
        conical_gradient = QConicalGradient(center_x, spinner_center_y, self._rotation_angle)
        conical_gradient.setColorAt(0.0, acc)
        conical_gradient.setColorAt(0.25, acc.darker(110))
        conical_gradient.setColorAt(0.5, acc.darker(130))
        conical_gradient.setColorAt(0.75, acc.darker(110))
        conical_gradient.setColorAt(1.0, acc)
        pen.setBrush(conical_gradient)
        painter.setPen(pen)
        
        arc_rect = QRect(
            int(center_x - loader_radius),
            int(spinner_center_y - loader_radius),
            int(loader_radius * 2),
            int(loader_radius * 2)
        )
        start_angle = int(self._rotation_angle * 16)  # Qt uses 1/16th degree units
        span_angle = int(270 * 16)  # 270 degree arc
        painter.drawArc(arc_rect, start_angle, span_angle)
        
        # Optional startup tip message above the spinner (one line, centered, dimmed)
        if getattr(self, "_loading_tip_message", None):
            font = painter.font()
            font.setPointSize(10)
            font.setBold(False)
            painter.setFont(font)
            tip_color = QColor(self._overlay_text)
            tip_color.setAlphaF(0.72)  # slightly brighter for readability while still subtler than "Loading..."
            painter.setPen(tip_color)
            tip_rect = painter.fontMetrics().boundingRect(self._loading_tip_message)
            tip_x = int(center_x - tip_rect.width() / 2)
            tip_y = int(spinner_center_y - loader_radius - 38)  # higher above spinner
            painter.drawText(tip_x, tip_y, self._loading_tip_message)
        
        # In micro mode the overlay is short; hide status text and dots so they don't get cut off
        parent_win = self.window()
        mini_mode = getattr(parent_win, "mini_mode_state", 0) if parent_win else 0
        if mini_mode != 2:
            # Draw pulsing status text (theme text color with pulse opacity)
            font = painter.font()
            font.setPointSize(14)
            font.setBold(True)
            painter.setFont(font)
            text_color = QColor(self._overlay_text)
            text_color.setAlphaF(self._pulse_opacity)
            painter.setPen(text_color)
            
            text = getattr(self, "_status_text", None) or LOADING_OVERLAY_STATUS_LOADING
            text_rect = painter.fontMetrics().boundingRect(text)
            text_x = int(center_x - text_rect.width() / 2)
            text_y = int(center_y + loader_radius + 30)
            
            painter.drawText(text_x, text_y, text)
            
            # Draw three pulsing dots below text
            dot_radius = 4
            dot_spacing = 12
            dots_start_x = center_x - (dot_spacing * 1.5)
            dots_y = center_y + loader_radius + 50
            
            for i in range(3):
                dot_x = dots_start_x + (i * dot_spacing)
                dot_opacity = max(0.3, self._pulse_opacity - (i * 0.2))
                base_color = self._overlay_accent
                dot_brightness = 1.0 + (i * 0.15)
                dot_color = QColor(
                    min(255, int(base_color.red() * dot_brightness)),
                    min(255, int(base_color.green() * dot_brightness)),
                    min(255, int(base_color.blue() * dot_brightness))
                )
                dot_color.setAlphaF(dot_opacity)
                painter.setBrush(QBrush(dot_color))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(
                    int(dot_x - dot_radius),
                    int(dots_y - dot_radius),
                    int(dot_radius * 2),
                    int(dot_radius * 2)
                )

# ============================================================================
# COVER ART LOADING WIDGET CLASS
# ============================================================================

class CoverArtLoadingWidget(QWidget):
    """Loading animation widget for nano/mini/micro cover art area. Theme-aware via set_accent_hex(accent)."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        # Set widget to be transparent and positioned over cover art
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)  # Don't block clicks
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        # Accent color for spinner (default Bandcamp-style cyan; updated by parent apply_theme_styles)
        self._accent_hex = "#1da0c3"
        
        # Animation properties
        self._rotation_angle = 0
        self._pulse_opacity = 1.0
        
        # Setup rotation animation (clockwise: 360 to 0)
        self.rotation_animation = QPropertyAnimation(self, b"rotation_angle")
        self.rotation_animation.setDuration(1500)  # 1.5 seconds per rotation
        self.rotation_animation.setStartValue(360)
        self.rotation_animation.setEndValue(0)
        self.rotation_animation.setLoopCount(-1)  # Infinite loop
        self.rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)
        
        # Setup pulse animation for subtle feedback
        self.pulse_animation = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation.setDuration(1200)  # 1.2 second cycle
        self.pulse_animation.setStartValue(0.7)
        self.pulse_animation.setEndValue(1.0)
        self.pulse_animation.setLoopCount(1)
        self.pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        # Reverse pulse animation
        self.pulse_animation_reverse = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation_reverse.setDuration(1200)
        self.pulse_animation_reverse.setStartValue(1.0)
        self.pulse_animation_reverse.setEndValue(0.7)
        self.pulse_animation_reverse.setLoopCount(1)
        self.pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        # Chain animations
        self.pulse_animation.finished.connect(self.pulse_animation_reverse.start)
        self.pulse_animation_reverse.finished.connect(self.pulse_animation.start)
        
        # Connect animations to repaint
        self.rotation_animation.valueChanged.connect(self.update)
        self.pulse_animation.valueChanged.connect(self.update)
        self.pulse_animation_reverse.valueChanged.connect(self.update)
    
    def get_rotation_angle(self):
        return self._rotation_angle
    
    def set_rotation_angle(self, value):
        self._rotation_angle = value
        self.update()
    
    def get_pulse_opacity(self):
        return self._pulse_opacity
    
    def set_pulse_opacity(self, value):
        self._pulse_opacity = value
        self.update()
    
    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)
    
    def set_accent_hex(self, accent_hex):
        """Update accent color (e.g. when theme changes). Called from parent apply_theme_styles."""
        if accent_hex and isinstance(accent_hex, str):
            h = accent_hex.strip().lstrip("#")[:6]
            if len(h) == 6:
                self._accent_hex = "#" + h
                self.update()
    
    def showEvent(self, event):
        """Start animations when shown."""
        super().showEvent(event)
        self.rotation_animation.start()
        self.pulse_animation.start()
    
    def hideEvent(self, event):
        """Stop animations when hidden."""
        super().hideEvent(event)
        self.rotation_animation.stop()
        self.pulse_animation.stop()
        self.pulse_animation_reverse.stop()
    
    def _accent_to_qcolors(self):
        """Return (base, dark1, dark2) QColors from self._accent_hex for gradient."""
        try:
            h = (self._accent_hex or "#1da0c3").lstrip("#")[:6]
            if len(h) != 6:
                return QColor(29, 160, 195), QColor(20, 140, 175), QColor(15, 120, 155)
            r = int(h[0:2], 16)
            g = int(h[2:4], 16)
            b = int(h[4:6], 16)
            base = QColor(r, g, b)
            dark1 = QColor(max(0, r - 20), max(0, g - 20), max(0, b - 20))
            dark2 = QColor(max(0, r - 35), max(0, g - 35), max(0, b - 35))
            return base, dark1, dark2
        except (ValueError, IndexError):
            return QColor(29, 160, 195), QColor(20, 140, 175), QColor(15, 120, 155)
    
    def paintEvent(self, event):
        """Paint loading animation with spinning circle."""
        if not self.isVisible():
            return
        
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        # Get center of widget (cover art area)
        center_x = self.width() / 2
        center_y = self.height() / 2
        
        # Draw spinning circle loader (smaller for 50px cover art)
        loader_radius = 15  # Smaller radius for compact space
        loader_width = 2
        
        # Create pen for spinner
        pen = QPen()
        pen.setWidth(loader_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        
        base, dark1, dark2 = self._accent_to_qcolors()
        conical_gradient = QConicalGradient(center_x, center_y, self._rotation_angle)
        conical_gradient.setColorAt(0.0, base)
        conical_gradient.setColorAt(0.25, dark1)
        conical_gradient.setColorAt(0.5, dark2)
        conical_gradient.setColorAt(0.75, dark1)
        conical_gradient.setColorAt(1.0, base)
        
        pen.setBrush(conical_gradient)
        painter.setPen(pen)
        
        # Draw arc (270 degrees, leaving a gap)
        rect = QRect(
            int(center_x - loader_radius),
            int(center_y - loader_radius),
            int(loader_radius * 2),
            int(loader_radius * 2)
        )
        
        start_angle = int(self._rotation_angle * 16)  # Qt uses 1/16th degree units
        span_angle = int(270 * 16)  # 270 degree arc
        
        painter.drawArc(rect, start_angle, span_angle)

# ============================================================================
# ANIMATED PLAY BUTTON CLASS
# ============================================================================

def paint_soft_row_fill(painter, rect, color_hex, alpha, *, accent_bar=False):
    """Rounded translucent list-row highlight; optional short accent bar on the left (now playing)."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    fill = QColor(color_hex)
    fill.setAlphaF(max(0.0, min(1.0, alpha)))
    painter.setBrush(fill)
    r = rect.adjusted(2, 1, -2, -1)
    painter.drawRoundedRect(r, 6, 6)
    if accent_bar:
        painter.setBrush(QColor(color_hex))
        h = max(6, int(r.height() * 0.56))
        painter.drawRoundedRect(QRectF(rect.left() - 0.5, r.center().y() - h / 2.0 + 1, 3, h), 1.5, 1.5)
    painter.restore()


class AnimatedPlayButton(QPushButton):
    """Play/Pause button with animated border when buffering."""

    hero_style = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._is_buffering = False
        self._accent_hex = "#4a90e2"  # Theme accent for buffering arc; updated via set_accent_hex when theme changes
        
        # Animation properties
        self._rotation_angle = 0
        self._pulse_opacity = 1.0
        
        # Setup rotation animation (clockwise: 360 to 0)
        self.rotation_animation = QPropertyAnimation(self, b"rotation_angle")
        self.rotation_animation.setDuration(1500)  # 1.5 seconds per rotation
        self.rotation_animation.setStartValue(360)
        self.rotation_animation.setEndValue(0)
        self.rotation_animation.setLoopCount(-1)  # Infinite loop
        self.rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)
        
        # Setup pulse animation for subtle feedback
        self.pulse_animation = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation.setDuration(1200)  # 1.2 second cycle
        self.pulse_animation.setStartValue(0.7)
        self.pulse_animation.setEndValue(1.0)
        self.pulse_animation.setLoopCount(1)
        self.pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        # Reverse pulse animation
        self.pulse_animation_reverse = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation_reverse.setDuration(1200)
        self.pulse_animation_reverse.setStartValue(1.0)
        self.pulse_animation_reverse.setEndValue(0.7)
        self.pulse_animation_reverse.setLoopCount(1)
        self.pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        # Chain animations
        self.pulse_animation.finished.connect(self.pulse_animation_reverse.start)
        self.pulse_animation_reverse.finished.connect(self.pulse_animation.start)
        
        # Connect animations to repaint
        self.rotation_animation.valueChanged.connect(self.update)
        self.pulse_animation.valueChanged.connect(self.update)
        self.pulse_animation_reverse.valueChanged.connect(self.update)
    
    def get_rotation_angle(self):
        return self._rotation_angle
    
    def set_rotation_angle(self, value):
        self._rotation_angle = value
        self.update()
    
    def get_pulse_opacity(self):
        return self._pulse_opacity
    
    def set_pulse_opacity(self, value):
        self._pulse_opacity = value
        self.update()
    
    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)
    
    def set_buffering(self, is_buffering):
        """Set buffering state and start/stop animations."""
        if is_buffering == self._is_buffering:
            return
        self._is_buffering = is_buffering
        running = QAbstractAnimation.State.Running
        if is_buffering:
            if self.rotation_animation.state() != running:
                self.rotation_animation.start()
            if (
                self.pulse_animation.state() != running
                and self.pulse_animation_reverse.state() != running
            ):
                self.pulse_animation.start()
        else:
            self.rotation_animation.stop()
            self.pulse_animation.stop()
            self.pulse_animation_reverse.stop()
            self._pulse_opacity = 1.0
        self.update()
    
    def set_accent_hex(self, accent_hex):
        """Update accent color for buffering arc (e.g. when theme/URL changes)."""
        if accent_hex and isinstance(accent_hex, str):
            h = accent_hex.strip().lstrip("#")[:6]
            if len(h) == 6:
                self._accent_hex = "#" + h
                self.update()
    
    def _paint_hero_disc(self):
        """Filled accent disc with a contrasting play/pause glyph (replaces the flat QSS look)."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self.rect()
        d = float(min(rect.width(), rect.height()) - 1)
        if d <= 4:
            painter.end()
            return
        cx, cy = rect.width() / 2.0, rect.height() / 2.0
        disc = QRectF(cx - d / 2.0, cy - d / 2.0, d, d)
        fill = QColor(self._accent_hex)
        if not fill.isValid():
            fill = QColor("#4a90e2")
        hovered = self.underMouse() or getattr(self, "_iv_manual_hover_on", False)
        if self.isDown():
            fill = fill.darker(118)
        elif hovered:
            fill = fill.lighter(116)
        if self._is_buffering:
            fill.setAlphaF(0.35)
        elif not self.isEnabled():
            fill.setAlphaF(0.4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawEllipse(disc)
        glyph = QColor("#ffffff" if _hex_luminance(self._accent_hex) <= 0.5 else "#1e1e1e")
        icon = self.icon()
        if not icon.isNull():
            side = max(8, int(round(d * 0.5)))
            dpr = self.devicePixelRatioF()
            try:
                pm = icon.pixmap(QSize(side, side), dpr)
            except TypeError:
                pm = icon.pixmap(QSize(side, side))
            tinted = QPixmap(pm.size())
            tinted.setDevicePixelRatio(pm.devicePixelRatio())
            tinted.fill(Qt.GlobalColor.transparent)
            tp = QPainter(tinted)
            tp.drawPixmap(0, 0, pm)
            tp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            tp.fillRect(tinted.rect(), glyph)
            tp.end()
            pdr = pm.devicePixelRatio() or 1.0
            bx, by, bw, bh, nudge = self._glyph_ink_box(icon, pm)
            gx = cx - (bx + bw / 2.0) / pdr + nudge * bw / pdr
            gy = cy - (by + bh / 2.0) / pdr
            painter.drawPixmap(QPointF(gx, gy), tinted)
        elif self.text():
            painter.setPen(glyph)
            painter.drawText(disc, Qt.AlignmentFlag.AlignCenter, self.text())
        if self.hasFocus() and self.property("keyboardFocus") in (True, "true"):
            ring = QPen(glyph)
            ring.setWidthF(1.5)
            painter.setPen(ring)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(disc.adjusted(2, 2, -2, -2))
        painter.end()

    def _glyph_ink_box(self, icon, pm):
        """Opaque-pixel bounds of the icon pixmap (font glyphs carry uneven padding) and an
        optical x-nudge for left-heavy shapes like the play triangle. Cached per icon + size."""
        key = (icon.cacheKey(), pm.width(), pm.height())
        cache = getattr(self, "_ink_cache", None)
        if cache is None:
            cache = self._ink_cache = {}
        hit = cache.get(key)
        if hit is not None:
            return hit
        img = pm.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        w, h = img.width(), img.height()
        cols = [0] * w
        min_x, min_y, max_x, max_y = w, h, -1, -1
        for y in range(h):
            for x in range(w):
                if img.pixelColor(x, y).alpha() > 40:
                    cols[x] += 1
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    min_y, max_y = min(min_y, y), max(max_y, y)
        if max_x < 0:
            result = (0, 0, w, h, 0.0)
        else:
            bw, bh = max_x - min_x + 1, max_y - min_y + 1
            third = max(1, bw // 3)
            left = sum(cols[min_x:min_x + third])
            right = sum(cols[max_x - third + 1:max_x + 1])
            nudge = 0.08 if right and left > 1.6 * right else 0.0
            result = (min_x, min_y, bw, bh, nudge)
        if len(cache) > 16:
            cache.clear()
        cache[key] = result
        return result

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        """Paint button with animated border when buffering."""
        if self.hero_style:
            self._paint_hero_disc()
        else:
            super().paintEvent(event)
        
        # Manual IV hover ring (QSS :hover fails after canvas menu dismiss in dual-HWND mode)
        if getattr(self, "_iv_manual_hover_on", False) and not self._is_buffering and not self.hero_style:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            try:
                r = int(self._accent_hex[1:3], 16)
                g = int(self._accent_hex[3:5], 16)
                b = int(self._accent_hex[5:7], 16)
            except (ValueError, IndexError, TypeError):
                r, g, b = 74, 144, 226
            pen = QPen(QColor(r, g, b))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rect = self.rect().adjusted(0, 0, -1, -1)
            radius = min(rect.width(), rect.height()) / 2.0
            painter.drawRoundedRect(rect, radius, radius)
        
        # If buffering, draw animated border
        if self._is_buffering:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            # Get button rectangle
            rect = self.rect()
            
            # Draw animated border (rotating arc)
            border_width = 2
            border_radius = min(rect.width(), rect.height()) / 2 - border_width / 2
            
            # Center of button
            center_x = rect.width() / 2
            center_y = rect.height() / 2
            
            # Create pen for animated border
            pen = QPen()
            pen.setWidth(border_width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            
            # Use themed accent (set via set_accent_hex when theme/URL changes)
            try:
                r = int(self._accent_hex[1:3], 16)
                g = int(self._accent_hex[3:5], 16)
                b = int(self._accent_hex[5:7], 16)
            except (ValueError, IndexError, TypeError):
                r, g, b = 74, 144, 226
            base_color = QColor(r, g, b)
            base_color.setAlphaF(self._pulse_opacity)
            
            # Create conical gradient for rotating border
            conical_gradient = QConicalGradient(center_x, center_y, self._rotation_angle)
            # Gradient from bright to dim for smooth rotation effect
            bright_color = QColor(r, g, b, int(255 * self._pulse_opacity))
            dim_color = QColor(r, g, b, int(255 * self._pulse_opacity * 0.3))
            conical_gradient.setColorAt(0.0, bright_color)
            conical_gradient.setColorAt(0.5, dim_color)
            conical_gradient.setColorAt(1.0, bright_color)
            
            pen.setBrush(conical_gradient)
            painter.setPen(pen)
            
            # Draw arc (270 degrees, leaving a gap) around button border
            arc_rect = QRect(
                int(center_x - border_radius),
                int(center_y - border_radius),
                int(border_radius * 2),
                int(border_radius * 2)
            )
            
            start_angle = int(self._rotation_angle * 16)  # Qt uses 1/16th degree units
            span_angle = int(270 * 16)  # 270 degree arc (3/4 circle)
            
            painter.drawArc(arc_rect, start_angle, span_angle)


class LoadingArcOverlay(QWidget):
    """Small overlay that draws the same rotating arc as AnimatedPlayButton (for use on account button etc.)."""
    
    def __init__(self, parent=None, accent_hex="#4a90e2"):
        super().__init__(parent)
        self._accent_hex = accent_hex
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self._rotation_angle = 0
        self._pulse_opacity = 1.0
        
        self.rotation_animation = QPropertyAnimation(self, b"rotation_angle")
        self.rotation_animation.setDuration(1500)
        self.rotation_animation.setStartValue(360)
        self.rotation_animation.setEndValue(0)
        self.rotation_animation.setLoopCount(-1)
        self.rotation_animation.setEasingCurve(QEasingCurve.Type.Linear)
        
        self.pulse_animation = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation.setDuration(1200)
        self.pulse_animation.setStartValue(0.7)
        self.pulse_animation.setEndValue(1.0)
        self.pulse_animation.setLoopCount(1)
        self.pulse_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        self.pulse_animation_reverse = QPropertyAnimation(self, b"pulse_opacity")
        self.pulse_animation_reverse.setDuration(1200)
        self.pulse_animation_reverse.setStartValue(1.0)
        self.pulse_animation_reverse.setEndValue(0.7)
        self.pulse_animation_reverse.setLoopCount(1)
        self.pulse_animation_reverse.setEasingCurve(QEasingCurve.Type.InOutSine)
        
        self.pulse_animation.finished.connect(self.pulse_animation_reverse.start)
        self.pulse_animation_reverse.finished.connect(self.pulse_animation.start)
        
        self.rotation_animation.valueChanged.connect(self.update)
        self.pulse_animation.valueChanged.connect(self.update)
        self.pulse_animation_reverse.valueChanged.connect(self.update)
    
    def get_rotation_angle(self):
        return self._rotation_angle
    
    def set_rotation_angle(self, value):
        self._rotation_angle = value
        self.update()
    
    def get_pulse_opacity(self):
        return self._pulse_opacity
    
    def set_pulse_opacity(self, value):
        self._pulse_opacity = value
        self.update()
    
    rotation_angle = Property(float, get_rotation_angle, set_rotation_angle)
    pulse_opacity = Property(float, get_pulse_opacity, set_pulse_opacity)
    
    def set_accent_hex(self, accent_hex):
        """Update accent color (e.g. when theme/URL changes)."""
        if accent_hex and isinstance(accent_hex, str):
            h = accent_hex.strip().lstrip("#")[:6]
            if len(h) == 6:
                self._accent_hex = "#" + h
                self.update()

    def start_animation(self):
        self._pulse_opacity = 0.7
        self.rotation_animation.start()
        self.pulse_animation.start()
        self.update()
    
    def stop_animation(self):
        self.rotation_animation.stop()
        self.pulse_animation.stop()
        self.pulse_animation_reverse.stop()
        self._pulse_opacity = 1.0
        self.update()
    
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = self.rect()
        border_width = 2
        border_radius = min(rect.width(), rect.height()) / 2 - border_width / 2
        center_x = rect.width() / 2
        center_y = rect.height() / 2
        pen = QPen()
        pen.setWidth(border_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        try:
            r = int(self._accent_hex[1:3], 16)
            g = int(self._accent_hex[3:5], 16)
            b = int(self._accent_hex[5:7], 16)
        except (ValueError, IndexError, TypeError):
            r, g, b = 74, 144, 226
        bright_color = QColor(r, g, b, int(255 * self._pulse_opacity))
        dim_color = QColor(r, g, b, int(255 * self._pulse_opacity * 0.3))
        conical_gradient = QConicalGradient(center_x, center_y, self._rotation_angle)
        conical_gradient.setColorAt(0.0, bright_color)
        conical_gradient.setColorAt(0.5, dim_color)
        conical_gradient.setColorAt(1.0, bright_color)
        pen.setBrush(conical_gradient)
        painter.setPen(pen)
        arc_rect = QRect(
            int(center_x - border_radius),
            int(center_y - border_radius),
            int(border_radius * 2),
            int(border_radius * 2)
        )
        start_angle = int(self._rotation_angle * 16)
        span_angle = int(270 * 16)
        painter.drawArc(arc_rect, start_angle, span_angle)


# ============================================================================
# TRACKLIST KEYBOARD ROW HIGHLIGHT (shared by all TracklistDelegate QListWidgets)
# ============================================================================

class TracklistKeyboardRowHighlightFilter(QObject):
    """Drive QListWidget._tracklist_paint_keyboard_row_highlight for TracklistDelegate paint (mouse vs Tab vs arrows)."""

    def __init__(self, list_widget: QListWidget, parent=None):
        super().__init__(parent or list_widget)
        self._list = list_widget

    def eventFilter(self, obj, event):
        w = self._list
        if w is None:
            return False
        try:
            vp = w.viewport()
        except RuntimeError:
            vp = None
        if obj is not w and obj is not vp:
            return False
        et = event.type()
        if et == QEvent.Type.MouseButtonPress:
            w._tracklist_paint_keyboard_row_highlight = False
            if vp is not None:
                vp.update()
            return False
        if et == QEvent.Type.FocusIn:
            if isinstance(event, QFocusEvent):
                r = event.reason()
                if r == Qt.FocusReason.MouseFocusReason:
                    w._tracklist_paint_keyboard_row_highlight = False
                elif r in (
                    Qt.FocusReason.TabFocusReason,
                    Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason,
                ):
                    w._tracklist_paint_keyboard_row_highlight = True
            if vp is not None:
                vp.update()
            return False
        if et == QEvent.Type.KeyPress:
            if not isinstance(event, QKeyEvent):
                return False
            if event.modifiers() != Qt.KeyboardModifier.NoModifier:
                return False
            if event.key() in (
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
                Qt.Key.Key_PageUp,
                Qt.Key.Key_PageDown,
                Qt.Key.Key_Home,
                Qt.Key.Key_End,
            ):
                w._tracklist_paint_keyboard_row_highlight = True
                if vp is not None:
                    vp.update()
            return False
        return False


class AlbumMenuKeyboardRowHighlightFilter(QObject):
    """Same behavior as TracklistKeyboardRowHighlightFilter for NanoMenuDelegate album lists (menu button + nano sidebar)."""

    def __init__(self, list_widget: QListWidget, parent=None):
        super().__init__(parent or list_widget)
        self._list = list_widget

    def eventFilter(self, obj, event):
        w = self._list
        if w is None:
            return False
        try:
            vp = w.viewport()
        except RuntimeError:
            vp = None
        if obj is not w and obj is not vp:
            return False
        et = event.type()
        if et == QEvent.Type.MouseButtonPress:
            w._album_menu_paint_keyboard_row_highlight = False
            if vp is not None:
                vp.update()
            return False
        if et == QEvent.Type.FocusIn:
            if isinstance(event, QFocusEvent):
                r = event.reason()
                if r == Qt.FocusReason.MouseFocusReason:
                    w._album_menu_paint_keyboard_row_highlight = False
                elif r in (
                    Qt.FocusReason.TabFocusReason,
                    Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason,
                ):
                    w._album_menu_paint_keyboard_row_highlight = True
            if vp is not None:
                vp.update()
            return False
        if et == QEvent.Type.KeyPress:
            if not isinstance(event, QKeyEvent):
                return False
            if event.modifiers() != Qt.KeyboardModifier.NoModifier:
                return False
            if event.key() in (
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
                Qt.Key.Key_PageUp,
                Qt.Key.Key_PageDown,
                Qt.Key.Key_Home,
                Qt.Key.Key_End,
            ):
                w._album_menu_paint_keyboard_row_highlight = True
                if vp is not None:
                    vp.update()
            return False
        return False


def install_album_menu_keyboard_row_highlight_filter(list_widget: QListWidget) -> None:
    """Install once per album menu QListWidget: idle current row = outline + accent text (not solid fill on open/click)."""
    if list_widget is None:
        return
    list_widget._album_menu_paint_keyboard_row_highlight = False
    old = getattr(list_widget, "_album_menu_kb_row_highlight_filter", None)
    if old is not None:
        try:
            list_widget.removeEventFilter(old)
            vp = list_widget.viewport()
            if vp is not None:
                vp.removeEventFilter(old)
        except RuntimeError:
            pass
    filt = AlbumMenuKeyboardRowHighlightFilter(list_widget)
    list_widget._album_menu_kb_row_highlight_filter = filt
    list_widget.installEventFilter(filt)
    vp = list_widget.viewport()
    if vp is not None:
        vp.installEventFilter(filt)


def install_tracklist_keyboard_row_highlight_filter(list_widget: QListWidget) -> None:
    """Install once per list: keeps current-row accent vs mouse-click 'selected' styling consistent for TracklistDelegate."""
    if list_widget is None:
        return
    list_widget._tracklist_paint_keyboard_row_highlight = False
    old = getattr(list_widget, "_tracklist_kb_row_highlight_filter", None)
    if old is not None:
        try:
            list_widget.removeEventFilter(old)
            vp = list_widget.viewport()
            if vp is not None:
                vp.removeEventFilter(old)
        except RuntimeError:
            pass
    filt = TracklistKeyboardRowHighlightFilter(list_widget)
    list_widget._tracklist_kb_row_highlight_filter = filt
    list_widget.installEventFilter(filt)
    vp = list_widget.viewport()
    if vp is not None:
        vp.installEventFilter(filt)


# ============================================================================
# PLAYLIST ITEM DELEGATE CLASS
# ============================================================================

class TracklistDelegate(QStyledItemDelegate):
    """Custom delegate for regular mode tracklist - two columns: track title on left, duration on right"""
    
    def __init__(self, parent=None, hide_info_icons=False, visual_only_icons=False, transparent_background=False):
        super().__init__(parent)
        # Create shared popup widget for all instances
        self._info_popup = None
        # Store view reference for click detection
        self._view = None
        # Flag to hide info icons (e.g., for tracklist menu button menu)
        self._hide_info_icons = hide_info_icons
        # Flag to show icons but make them non-clickable (visual only)
        self._visual_only_icons = visual_only_icons
        # Flag for image viewer playlist: paint semi-transparent item backgrounds
        self.transparent_background = transparent_background
        self._thumb_cache: dict[str, QPixmap] = {}

    def _get_thumb_pixmap(self, thumbnail_path: str | None):
        if not thumbnail_path:
            return None
        if thumbnail_path in self._thumb_cache:
            return self._thumb_cache[thumbnail_path]
        try:
            pm = QPixmap(thumbnail_path)
            if not pm.isNull():
                self._thumb_cache[thumbnail_path] = pm
                return pm
        except Exception:
            pass
        return None

    def _paint_search_hit_thumbnail(self, painter, option, thumb_pm) -> int:
        """Paint album thumb for track-search rows; returns extra left inset for title text."""
        thumb_size = 18
        left_pad = 8
        thumb_spacing = 6
        thumb_x = int(option.rect.left()) + left_pad
        thumb_y = int(option.rect.top()) + (int(option.rect.height()) - thumb_size) // 2
        thumb_rect = QRect(thumb_x, thumb_y, thumb_size, thumb_size)
        scaled = thumb_pm.scaled(
            thumb_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        painter.drawPixmap(thumb_rect, scaled, scaled.rect())
        return thumb_size + thumb_spacing

    def _playlist_search_query_for_view(self, vw) -> str:
        if vw is None:
            return ""
        return (getattr(vw, "_playlist_search_highlight_query", "") or "").strip()

    def _paint_track_row_title(
        self,
        painter,
        text,
        text_rect,
        font,
        base_color: QColor,
        palette: dict,
        *,
        vw,
        row: int,
        marquee_active: bool,
        on_accent_background: bool = False,
    ) -> None:
        from modules.playlist import paint_albumlist_title_with_optional_search_highlight

        accent_hex = palette.get("accent", "#4a90e2")
        text_primary_hex = palette.get("text_primary", "#e0e0e0")
        highlight = QColor(text_primary_hex) if on_accent_background else QColor(accent_hex)
        paint_albumlist_title_with_optional_search_highlight(
            painter,
            text,
            text_rect,
            font,
            base_color,
            highlight,
            self._playlist_search_query_for_view(vw),
            host=marquee_host_widget(vw),
            list_widget=vw if isinstance(vw, QListWidget) else None,
            row=row,
            marquee_active=marquee_active,
        )

    def helpEvent(self, event, view, option, index):
        """Show tooltip with full track name if truncated, or track info popup if hovering over info icon"""
        # Recovery guard: while the main window is in timer-exhaustion hold,
        # suppress all tooltip/help handling to avoid extra native tooltip/effect
        # window churn on Win32.
        try:
            host = view.window() if view else None
            hold_until = float(getattr(host, "_timer_exhaustion_hold_until", 0.0) or 0.0)
            if hold_until and time.time() < hold_until:
                return True
        except Exception:
            pass

        # Handle both ToolTip and Leave events
        if event.type() == QEvent.Type.ToolTip:
            if should_suppress_truncation_tooltip(marquee_host_widget(view)):
                return True
            # DEBUG: Log that helpEvent was called for tracklist
            logger.debug(f"[TRACKLIST TOOLTIP] helpEvent called - view={view}, index={index.row() if index.isValid() else 'invalid'}")
            
            # Get track data
            track_data = index.data(Qt.ItemDataRole.UserRole)
            logger.debug(f"[TRACKLIST TOOLTIP] track_data = {track_data}")
            
            if track_data:
                # Check for truncated track title (display_text is "01. Track Name" - same as painted)
                full_title = track_data.get('fullTitle', '')
                display_text = index.data(Qt.ItemDataRole.DisplayRole) or ''
                logger.debug(f"[TRACKLIST TOOLTIP] full_title = '{full_title}', display_text = '{display_text}'")
                
                if full_title and display_text:
                    # Calculate available width for title (same as paint method)
                    font = option.font
                    metrics = QFontMetrics(font)
                    left_padding = 8
                    right_padding = 4
                    text_rect = option.rect.adjusted(left_padding, 2, -right_padding, -2)
                    duration = track_data.get('duration', '')
                    track_info_for_width = track_data.get('trackInfo')
                    icon_column_width = 16 if track_info_for_width else 0
                    if duration:
                        actual_duration_width = metrics.horizontalAdvance(duration)
                        min_duration_width = metrics.horizontalAdvance("12:34:0")
                        duration_width = max(actual_duration_width, min_duration_width) + 2
                        duration_right = text_rect.right()
                        duration_left = duration_right - duration_width
                        icon_left = duration_left - icon_column_width if track_info_for_width else duration_left
                        icon_gap = 6 if track_info_for_width else 8
                        available_width = icon_left - text_rect.left() - icon_gap if track_info_for_width else duration_left - text_rect.left() - 8
                    else:
                        if track_info_for_width:
                            available_width = text_rect.right() - icon_column_width - 2 - text_rect.left()
                        else:
                            available_width = text_rect.width()
                    # Check if displayed text (e.g. "01. Track Name") would be truncated
                    display_width = metrics.horizontalAdvance(display_text)
                    if display_width > available_width:
                        # Hide info popup if showing
                        if self._info_popup:
                            self._info_popup.hide_popup()
                        # Show full display text in tooltip (matches what's painted, e.g. "01. Full Track Name")
                        logger.debug(f"[TRACKLIST TOOLTIP] Showing tooltip (truncated): '{display_text}'")
                        QToolTip.showText(event.globalPos(), display_text, view)
                        return True
                else:
                    logger.debug(f"[TRACKLIST TOOLTIP] full_title or display_text empty, not showing tooltip")
            else:
                logger.debug(f"[TRACKLIST TOOLTIP] No track_data available")
            # IMPORTANT: We are intentionally suppressing Qt's default tooltip/help behavior
            # when we don't have our own tooltip content to show.
            #
            # During startup (and sometimes during rapid URL transitions), `track_data` can be
            # temporarily unavailable; calling `super().helpEvent()` in that state can cause
            # Qt to create extra native windows/effects and contribute to Win32 handle exhaustion.
            return True
        # Leave events (or any non-tooltip help events) fall back to default behavior.
        logger.debug(f"[TRACKLIST TOOLTIP] Calling super().helpEvent()")
        return super().helpEvent(event, view, option, index)

    @staticmethod
    def _info_icon_cursor_over_rect(option, icon_rect):
        """True when the cursor is over icon_rect (viewport coords; same as option.rect-derived geometry)."""
        if icon_rect is None or not icon_rect.isValid() or icon_rect.isEmpty():
            return False
        vw = option.widget
        if vw is None:
            return False
        try:
            vp = vw.viewport() if hasattr(vw, "viewport") and vw.viewport() is not None else vw
            return icon_rect.contains(vp.mapFromGlobal(QCursor.pos()))
        except RuntimeError:
            return False

    @staticmethod
    def _info_icon_keyboard_subfocus(option, index):
        """True when the tracklist list widget uses keyboard subfocus on the info icon (regular mode)."""
        vw = option.widget
        if vw is None or not vw.hasFocus():
            return False
        if not getattr(vw, "_tracklist_keyboard_info_subfocus", False):
            return False
        try:
            return index.row() == vw.currentRow()
        except Exception:
            return False
    
    def editorEvent(self, event, model, option, index):
        """Handle editor events (mouse clicks) to show track info popup on icon click"""
        # If icons are visual-only, don't handle clicks on them
        if self._visual_only_icons:
            return super().editorEvent(event, model, option, index)
        
        # Handle both press and release to properly intercept clicks
        if event.type() == QEvent.Type.MouseButtonPress or event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                # Get track data
                track_data = index.data(Qt.ItemDataRole.UserRole)
                if track_data:
                    track_info = track_data.get('trackInfo')
                    duration = track_data.get('duration', '')
                    
                    # Check if click is on info icon
                    if track_info:
                        # Calculate icon position (same as in paint method)
                        icon_column_width = 16
                        left_padding = 8
                        right_padding = 4
                        text_rect = option.rect.adjusted(left_padding, 2, -right_padding, -2)
                        
                        # Calculate icon position
                        if duration:
                            font = option.font
                            metrics = QFontMetrics(font)
                            actual_duration_width = metrics.horizontalAdvance(duration)
                            min_duration_width = metrics.horizontalAdvance("12:34:0")
                            duration_width = max(actual_duration_width, min_duration_width) + 2
                            duration_right = text_rect.right()
                            duration_left = duration_right - duration_width
                            icon_left = duration_left - icon_column_width
                        else:
                            # Calculate title right edge first
                            title_right = text_rect.right() - icon_column_width - 4
                            icon_left = title_right + 4
                        
                        icon_rect = QRect(icon_left, text_rect.top(), icon_column_width, text_rect.height())
                        
                        # Check if click is within icon area
                        mouse_pos = event.pos()
                        if icon_rect.contains(mouse_pos):
                            # Mark this index as having icon clicked - will be checked in itemClicked handler
                            # Store the index in the delegate so itemClicked can check it
                            view = option.widget if hasattr(option, 'widget') else None
                            if view:
                                # Store the clicked index to prevent itemClicked from playing track
                                if not hasattr(self, '_icon_clicked_indexes'):
                                    self._icon_clicked_indexes = set()
                                self._icon_clicked_indexes.add(index.row())
                                
                                # Handle on both press and release to ensure we catch clicks on selected items
                                # For selected items, the press event might be consumed by selection, so we need to handle it
                                if event.type() == QEvent.Type.MouseButtonPress:
                                    # On press, just mark it and consume the event to prevent selection
                                    # The actual popup will be shown on release
                                    return True
                                elif event.type() == QEvent.Type.MouseButtonRelease:
                                    # Format track info: extract links and format
                                    formatted_info, link_map = TrackInfoPopup._extract_links_and_format_info(track_info)
                                    
                                    # Store link map for later use in show_info
                                    if not hasattr(self, '_info_popup') or not self._info_popup:
                                        popup_parent, _ = _resolve_popup_parent_and_palette(view)
                                        self._info_popup = TrackInfoPopup(popup_parent)
                                    self._info_popup._link_map = link_map
                                    
                                    if formatted_info:
                                        logger.debug(f"[TRACKLIST] Showing track info popup on icon click")
                                        # Use custom popup
                                        if not self._info_popup:
                                            # Get the view's window as parent for the popup
                                            popup_parent, _ = _resolve_popup_parent_and_palette(view)
                                            self._info_popup = TrackInfoPopup(popup_parent)
                                        
                                        # Get global position for popup
                                        if view:
                                            global_pos = view.mapToGlobal(event.pos())
                                        else:
                                            # Fallback to current cursor position
                                            from PySide6.QtGui import QCursor
                                            global_pos = QCursor.pos()
                                        
                                        # Always close existing popup first, then show new one
                                        if self._info_popup.isVisible():
                                            self._info_popup.hide_popup()
                                        
                                        row_track_name = track_name_from_tracklist_item_data(track_data)
                                        # Show new popup (use QTimer to ensure it shows after hide completes)
                                        QTimer.singleShot(
                                            10,
                                            lambda p=self._info_popup, fi=formatted_info, gp=global_pos, tn=row_track_name: p.show_info(
                                                fi, gp, "Track Info", track_name=tn
                                            ),
                                        )
                                    
                                    # Clear the flag after a short delay to allow itemClicked check
                                    QTimer.singleShot(50, lambda: self._icon_clicked_indexes.discard(index.row()) if hasattr(self, '_icon_clicked_indexes') else None)
                            
                            # Return True to indicate we handled the event
                            return True
        
        # Let other events pass through normally
        return super().editorEvent(event, model, option, index)
    
    def paint(self, painter, option, index):
        """Paint the item with two columns: title on left, duration on right"""
        p = _get_palette_for_delegate(option.widget) if option.widget else (dict(DARK_THEME) if DARK_THEME else {})
        bg_main = QColor(p.get("bg_main", "#2b2b2b"))
        bg_hover = QColor(p.get("bg_hover", "#3a3a3a"))
        accent_hex = p.get("accent", "#4a90e2")
        accent = QColor(accent_hex)
        text_primary = QColor(p.get("text_primary", "#e0e0e0"))
        text_secondary = QColor(p.get("text_secondary", "#b0b0b0"))
        text_on_accent_q = QColor("#ffffff" if _hex_luminance(accent_hex) <= 0.5 else "#1e1e1e")
        # Check if this is the current item (using custom data role)
        is_current = index.data(Qt.ItemDataRole.UserRole + 1)  # Custom role for current item

        vw = option.widget
        # Check if item is being hovered
        is_hovered = option.state & QStyle.StateFlag.State_MouseOver
        try:
            from modules.iv_manual_hover import apply_iv_manual_list_hover

            is_hovered = apply_iv_manual_list_hover(vw, index.row(), bool(is_hovered))
        except Exception:
            is_hovered = bool(is_hovered)

        # Get track data
        track_data = index.data(Qt.ItemDataRole.UserRole)
        display_text = index.data(Qt.ItemDataRole.DisplayRole) or ''
        duration = track_data.get('duration', '') if track_data else ''
        track_info = track_data.get('trackInfo') if track_data else None
        is_playable = track_data.get('isPlayable', True) if track_data else True

        is_kb_focus_row = False
        if vw is not None and track_data:
            try:
                if isinstance(vw, QListWidget) and vw.hasFocus() and vw.currentRow() == index.row():
                    # Regular tracklist sets this False on mouse focus/press so currentRow+focus
                    # does not look like keyboard "hover" after a click (see RegularPlayerTracklistKeyboardFilter).
                    kb_paint = getattr(vw, "_tracklist_paint_keyboard_row_highlight", True)
                    is_kb_focus_row = bool(kb_paint)
            except RuntimeError:
                pass

        # Now-playing row: accent fill only when keyboard-highlighting that row, not from mouse hover alone
        # (mouse on current track keeps outline + accent text "selected" look).
        if is_current:
            row_active = is_playable and is_kb_focus_row
        else:
            row_active = is_playable and (is_hovered or is_kb_focus_row)

        # Placeholder/spacer rows: no track_data means these are non-track entries
        # (e.g., "No album loaded", "No tracks found", or blank spacer padding at bottom).
        # Paint them with no hover styling so they remain visually subtle.
        if not track_data:
            # Clear selection state to prevent default highlighting
            option.state &= ~QStyle.StateFlag.State_Selected
            option.state &= ~QStyle.StateFlag.State_HasFocus

            if not self.transparent_background:
                painter.fillRect(option.rect, bg_main)

            # If there is text (placeholders), draw it in muted gray; if it's blank, it's just spacer padding.
            if str(display_text).strip():
                painter.setPen(text_secondary)
                font = option.font
                painter.setFont(font)
                metrics = QFontMetrics(font)
                left_padding = 8
                right_padding = 4
                text_rect = option.rect.adjusted(left_padding, 2, -right_padding, -2)
                elided_text = metrics.elidedText(str(display_text), Qt.TextElideMode.ElideRight, text_rect.width())
                painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_text)
            return
        
        # Clear selection state to prevent default highlighting
        option.state &= ~QStyle.StateFlag.State_Selected
        option.state &= ~QStyle.StateFlag.State_HasFocus
        
        if not self.transparent_background:
            painter.fillRect(option.rect, QColor(bg_main))
        if is_current:
            paint_soft_row_fill(painter, option.rect, accent_hex, 0.26 if row_active else 0.14, accent_bar=True)
        elif row_active:
            paint_soft_row_fill(painter, option.rect, QColor(text_primary).name(), 0.09)
        
        # Unplayable tracks (e.g. pre-release): use theme text color at reduced opacity; no hover state (0.55 readable on dark and light)
        if not is_playable:
            text_color = QColor(text_primary)
            text_color.setAlphaF(0.55)
        elif is_current:
            text_color = QColor(accent)
        elif track_data.get("external"):
            text_color = QColor("#a8c8ff")
        else:
            text_color = QColor(text_primary)
        
        painter.setPen(text_color)
        font = option.font
        painter.setFont(font)
        metrics = QFontMetrics(font)
        
        # Calculate padding - reduced right padding to give more space to track name
        left_padding = 8
        right_padding = 4  # Reduced from 8 to 4 to minimize space on right side of duration
        if track_data and track_data.get("is_search_hit"):
            thumb_path = index.data(Qt.ItemDataRole.UserRole + 4)
            thumb_pm = self._get_thumb_pixmap(thumb_path) if thumb_path else None
            if thumb_pm:
                left_padding += self._paint_search_hit_thumbnail(painter, option, thumb_pm)
        text_rect = option.rect.adjusted(left_padding, 2, -right_padding, -2)
        
        # Calculate icon column width if track info exists and icons are not hidden
        icon_column_width = 0
        if track_info and not self._hide_info_icons:
            icon_column_width = 16  # 16px for icon column (icon + minimal padding) - reduced for more track name space
        
        # If we have duration, split into columns (title, optional icon, duration)
        if duration:
            # Calculate actual duration width
            actual_duration_width = metrics.horizontalAdvance(duration)
            # Reserve minimum width for duration (enough for "12:34:56" format)
            min_duration_width = metrics.horizontalAdvance("12:34:0")
            # Use actual width with minimal padding
            duration_width = max(actual_duration_width, min_duration_width) + 2  # Minimal padding for duration
            
            # Position duration column - right edge
            duration_right = text_rect.right()
            duration_left = duration_right - duration_width
            
            # Icon column (if track info exists and icons are not hidden) - positioned between title and duration
            # Position icon right before duration with minimal gap
            icon_left = duration_left - icon_column_width if (track_info and not self._hide_info_icons) else duration_left
            icon_gap = 4  # Gap between title and icon
            icon_duration_gap = 0  # No gap between icon and duration (icon column ends where duration starts)
            # Reduce icon column width further to give more room for track name
            if track_info and not self._hide_info_icons:
                icon_column_width = 16  # Reduced from 18px to 16px for tighter spacing
                icon_left = duration_left - icon_column_width  # Recalculate with new width
            
            # Left column: track title (adjust for icon column if present)
            title_right = icon_left - icon_gap if (track_info and not self._hide_info_icons) else duration_left - 8
            left_rect = QRect(text_rect.left(), text_rect.top(), 
                            title_right - text_rect.left(), text_rect.height())
            _marquee_on = is_hovered or is_kb_focus_row
            self._paint_track_row_title(
                painter,
                display_text,
                left_rect,
                font,
                text_color,
                p,
                vw=vw,
                row=index.row(),
                marquee_active=_marquee_on,
                on_accent_background=False,
            )
            
            # Middle column: info icon button (if track info exists and icons are not hidden)
            if track_info and not self._hide_info_icons:
                icon_rect = QRect(icon_left, text_rect.top(), icon_column_width, text_rect.height())
                
                # Draw button background with hover/active states (like playlist titlebar buttons)
                # Skip hover styling for visual-only icons (non-clickable)
                button_rect = icon_rect.adjusted(1, 1, -1, -1)  # Slightly smaller for padding
                
                # Icon hit-target outline when pointer/keyboard is on the icon (not whole-row hover).
                # Pen matches title/duration: accent for idle now-playing, on-accent when row is hover/focus, etc.
                if (
                    (
                        self._info_icon_cursor_over_rect(option, icon_rect)
                        or self._info_icon_keyboard_subfocus(option, index)
                    )
                    and not self._visual_only_icons
                ):
                    pen = QPen(text_color)
                    pen.setWidth(1)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(button_rect, 3, 3)
                    painter.setPen(text_color)  # Restore text color
                
                # Draw info icon - match text color
                # Detect Windows version for icon sizing (Windows 7/10 render icons larger than Windows 11)
                is_windows_11 = False
                try:
                    import platform
                    if platform.system() == "Windows":
                        version = platform.version()
                        if version.startswith("10.0.22") or int(version.split('.')[0]) >= 10:
                            build = int(version.split('.')[2]) if len(version.split('.')) > 2 else 0
                            is_windows_11 = build >= 22000
                except:
                    pass
                
                icon_font = QFont(font)
                # Adjust font size based on Windows version (Windows 7/10 need smaller size to match Windows 11 appearance)
                icon_font_pixel_size = 14 if is_windows_11 else 6
                icon_font.setPixelSize(icon_font_pixel_size)
                # Use a serif font for the icon to make it more stylized (only affects text fallback, not QtAwesome icons)
                icon_font.setFamily("Times New Roman")  # Serif font for more interesting "i" appearance
                painter.setFont(icon_font)
                
                # Try to use QtAwesome icon, fallback to text
                if HAS_QT_AWESOME:
                    try:
                        icon = None
                        icon_pixmap = None
                        # Adjust icon size based on Windows version (Windows 7/10 need smaller size to match Windows 11 appearance)
                        icon_size = QSize(14, 14) if is_windows_11 else QSize(6, 6)
                        
                        # Try multiple icon name formats (like notification buttons)
                        # Try with explicit fa5r prefix first (outline style - lighter)
                        icon = get_icon('fa5r.info-circle', color=text_color.name())
                        if not icon or icon.isNull():
                            # Try with explicit fa5 prefix (solid style)
                            icon = get_icon('fa5.info-circle', color=text_color.name())
                        if not icon or icon.isNull():
                            # Try without prefix to let get_icon add it
                            icon = get_icon('info-circle', color=text_color.name())
                        
                        if icon and not icon.isNull():
                            if not paint_icon_centered(painter, icon, button_rect, icon_size):
                                painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                        else:
                            # Icon is null - fallback to text with serif font
                            painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                    except Exception as e:
                        # Fallback to text icon on error (with serif font)
                        logger.debug(f"Error loading info icon: {e}")
                        painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                else:
                    # Fallback to text icon (with serif font)
                    painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                
                # Restore original font
                painter.setFont(font)
            
            # Right column: duration (right-aligned, flush with reduced right padding)
            right_rect = QRect(duration_left, text_rect.top(), 
                             duration_width, text_rect.height())
            painter.drawText(right_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, duration)
        else:
            # No duration - adjust for icon column if present
            if track_info:
                # Title column (with space for icon)
                title_right = text_rect.right() - icon_column_width - 6
                left_rect = QRect(text_rect.left(), text_rect.top(), 
                                title_right - text_rect.left(), text_rect.height())
                self._paint_track_row_title(
                    painter,
                    display_text,
                    left_rect,
                    font,
                    text_color,
                    p,
                    vw=vw,
                    row=index.row(),
                    marquee_active=is_hovered or is_kb_focus_row,
                    on_accent_background=False,
                )
                
                # Icon column
                icon_rect = QRect(title_right + 4, text_rect.top(), icon_column_width, text_rect.height())
                button_rect = icon_rect.adjusted(1, 1, -1, -1)
                if (
                    (
                        self._info_icon_cursor_over_rect(option, icon_rect)
                        or self._info_icon_keyboard_subfocus(option, index)
                    )
                    and not self._visual_only_icons
                ):
                    pen = QPen(text_color)
                    pen.setWidth(1)
                    painter.setPen(pen)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(button_rect, 3, 3)
                    painter.setPen(text_color)
                # Draw info icon - match text color
                # Detect Windows version for icon sizing (Windows 7/10 render icons larger than Windows 11)
                is_windows_11 = False
                try:
                    import platform
                    if platform.system() == "Windows":
                        version = platform.version()
                        if version.startswith("10.0.22") or int(version.split('.')[0]) >= 10:
                            build = int(version.split('.')[2]) if len(version.split('.')) > 2 else 0
                            is_windows_11 = build >= 22000
                except:
                    pass
                
                # Create a copy of the font to avoid modifying the original
                icon_font = QFont(font)
                # Adjust font size based on Windows version (Windows 7/10 need smaller size to match Windows 11 appearance)
                icon_font_pixel_size = 14 if is_windows_11 else 6
                icon_font.setPixelSize(icon_font_pixel_size)
                # Use a serif font for the icon to make it more stylized (only affects text fallback, not QtAwesome icons)
                icon_font.setFamily("Times New Roman")  # Serif font for more interesting "i" appearance
                painter.setFont(icon_font)
                
                # Try to use QtAwesome icon, fallback to text
                if HAS_QT_AWESOME:
                    try:
                        icon = None
                        icon_pixmap = None
                        # Adjust icon size based on Windows version (Windows 7/10 need smaller size to match Windows 11 appearance)
                        icon_size = QSize(14, 14) if is_windows_11 else QSize(6, 6)  # Small icon to match text size
                        
                        # Try multiple icon name formats (like notification buttons)
                        # Try with explicit fa5r prefix first (outline style - lighter)
                        icon = get_icon('fa5r.info-circle', color=text_color.name())
                        if not icon or icon.isNull():
                            # Try with explicit fa5 prefix (solid style)
                            icon = get_icon('fa5.info-circle', color=text_color.name())
                        if not icon or icon.isNull():
                            # Try without prefix to let get_icon add it
                            icon = get_icon('info-circle', color=text_color.name())
                        
                        if icon and not icon.isNull():
                            if not paint_icon_centered(painter, icon, icon_rect, icon_size):
                                painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                        else:
                            # Icon is null - fallback to text with serif font
                            painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                    except Exception as e:
                        # Fallback to text icon on error (with serif font)
                        logger.debug(f"Error loading info icon: {e}")
                        painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                else:
                    # Fallback to text icon (with serif font)
                    painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter, "ℹ")
                
                # Restore font
                painter.setFont(font)
            else:
                # No duration, no icon - just show title (full width)
                self._paint_track_row_title(
                    painter,
                    display_text,
                    text_rect,
                    font,
                    text_color,
                    p,
                    vw=vw,
                    row=index.row(),
                    marquee_active=is_hovered or is_kb_focus_row,
                    on_accent_background=False,
                )


# ============================================================================
# CUSTOM TRACK INFO POPUP WIDGET
# ============================================================================

def _try_copy_qtextedit_selection(text_edit: QTextEdit) -> bool:
    try:
        if text_edit is None or not text_edit.isVisible():
            return False
        if not text_edit.textCursor().hasSelection():
            return False
        text_edit.copy()
        return True
    except Exception:
        return False


def copy_linkable_text_in_popup(host: QWidget) -> bool:
    """Copy from the focused or any visible QTextEdit child (album/track/artist info popups)."""
    if host is None:
        return False
    fw = QApplication.focusWidget()
    if fw is not None and host.isAncestorOf(fw) and isinstance(fw, QTextEdit):
        if _try_copy_qtextedit_selection(fw):
            return True
    for te in host.findChildren(QTextEdit):
        if _try_copy_qtextedit_selection(te):
            return True
    return False


def install_info_popup_copy_shortcut(host: QWidget):
    """Ctrl+C while popup (or a child) is active copies selected info text."""
    sc = QShortcut(QKeySequence.StandardKey.Copy, host)
    sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
    sc.activated.connect(lambda h=host: copy_linkable_text_in_popup(h))
    host._info_popup_copy_shortcut = sc
    return sc


_INFO_POPUP_CLASS_NAMES = frozenset(
    ("TrackInfoPopup", "AlbumArtistSupportPopup", "ArtistInfoPopup")
)


def _info_popup_host_at_global_pos(global_pos):
    """Return the info popup that owns the pixel at global_pos (topmost under cursor)."""
    try:
        w = QApplication.widgetAt(global_pos)
    except Exception:
        return None
    seen = set()
    while w is not None and id(w) not in seen:
        seen.add(id(w))
        if type(w).__name__ in _INFO_POPUP_CLASS_NAMES:
            return w
        w = w.parentWidget()
    return None


def _info_popup_should_hover_raise(popup):
    """True when popup may raise on hover — suppressed if another info popup owns the cursor pixel."""
    if popup is None or not popup.isVisible():
        return False
    host = _info_popup_host_at_global_pos(QCursor.pos())
    return host is None or host is popup


_INFO_POPUP_CORNER_GRIP_SIZE = 12
_INFO_POPUP_EDGE_GRIP_THICKNESS = 5
_INFO_POPUP_SIZE_GRIP_SIZE = 16
_INFO_POPUP_TITLE_BAR_HEIGHT = 28


def _info_popup_begin_resize(popup, edge, global_pos):
    popup._resizing = True
    popup._resize_edge = edge
    popup._resize_start_pos = global_pos
    popup._resize_start_geometry = popup.geometry()


def _info_popup_apply_resize_from_global(popup, global_pos):
    if not getattr(popup, "_resizing", False):
        return
    delta = global_pos - popup._resize_start_pos
    geom = popup._resize_start_geometry
    if popup._resize_edge == 'top-left':
        new_x = geom.x() + delta.x()
        new_y = geom.y() + delta.y()
        new_width = geom.width() - delta.x()
        new_height = geom.height() - delta.y()
        if new_width >= popup.minimumWidth() and new_height >= popup.minimumHeight():
            popup.setGeometry(new_x, new_y, new_width, new_height)
    elif popup._resize_edge == 'top-right':
        new_y = geom.y() + delta.y()
        new_width = geom.width() + delta.x()
        new_height = geom.height() - delta.y()
        if new_width >= popup.minimumWidth() and new_height >= popup.minimumHeight():
            popup.setGeometry(geom.x(), new_y, new_width, new_height)
    elif popup._resize_edge == 'bottom-left':
        new_x = geom.x() + delta.x()
        new_width = geom.width() - delta.x()
        new_height = geom.height() + delta.y()
        if new_width >= popup.minimumWidth() and new_height >= popup.minimumHeight():
            popup.setGeometry(new_x, geom.y(), new_width, new_height)
    elif popup._resize_edge == 'bottom-right':
        new_width = geom.width() + delta.x()
        new_height = geom.height() + delta.y()
        if new_width >= popup.minimumWidth() and new_height >= popup.minimumHeight():
            popup.setGeometry(geom.x(), geom.y(), new_width, new_height)
    elif popup._resize_edge == 'left':
        new_x = geom.x() + delta.x()
        new_width = geom.width() - delta.x()
        if new_width >= popup.minimumWidth():
            popup.setGeometry(new_x, geom.y(), new_width, geom.height())
    elif popup._resize_edge == 'right':
        new_width = geom.width() + delta.x()
        if new_width >= popup.minimumWidth():
            popup.setGeometry(geom.x(), geom.y(), new_width, geom.height())
    elif popup._resize_edge == 'top':
        new_y = geom.y() + delta.y()
        new_height = geom.height() - delta.y()
        if new_height >= popup.minimumHeight():
            popup.setGeometry(geom.x(), new_y, geom.width(), new_height)
    elif popup._resize_edge == 'bottom':
        new_height = geom.height() + delta.y()
        if new_height >= popup.minimumHeight():
            popup.setGeometry(geom.x(), geom.y(), geom.width(), new_height)


def _info_popup_end_resize(popup):
    popup._resizing = False
    popup._resize_edge = None
    popup.unsetCursor()


def _info_popup_make_resize_grip(popup, *, edge=None, corner=None, cursor):
    g = QWidget(popup)
    g.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    g.setStyleSheet("background: transparent;")
    g.setCursor(cursor)
    g._info_grip_edge = edge
    g._info_grip_corner = corner

    def _press(e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        resize_edge = corner or edge
        if corner == 'tl':
            resize_edge = 'top-left'
        elif corner == 'tr':
            resize_edge = 'top-right'
        elif corner == 'bl':
            resize_edge = 'bottom-left'
        elif corner == 'br':
            resize_edge = 'bottom-right'
        _info_popup_begin_resize(popup, resize_edge, e.globalPosition().toPoint())
        g.grabMouse()
        e.accept()

    def _move(e):
        if getattr(popup, "_resizing", False) and (e.buttons() & Qt.MouseButton.LeftButton):
            _info_popup_apply_resize_from_global(popup, e.globalPosition().toPoint())
            e.accept()

    def _release(e):
        if e.button() == Qt.MouseButton.LeftButton:
            _info_popup_end_resize(popup)
            if g.mouseGrabber() == g:
                g.releaseMouse()
            e.accept()

    g.mousePressEvent = _press
    g.mouseMoveEvent = _move
    g.mouseReleaseEvent = _release
    g.show()
    return g


def _info_popup_create_resize_grips(popup):
    """Raised edge/corner grips (IV-style) so resize cursors work over scroll/text content."""
    popup._info_resize_grips = [
        _info_popup_make_resize_grip(popup, corner='tl', cursor=Qt.CursorShape.SizeFDiagCursor),
        _info_popup_make_resize_grip(popup, corner='tr', cursor=Qt.CursorShape.SizeBDiagCursor),
        _info_popup_make_resize_grip(popup, corner='bl', cursor=Qt.CursorShape.SizeBDiagCursor),
        _info_popup_make_resize_grip(popup, edge='left', cursor=Qt.CursorShape.SizeHorCursor),
        _info_popup_make_resize_grip(popup, edge='right', cursor=Qt.CursorShape.SizeHorCursor),
        _info_popup_make_resize_grip(popup, edge='bottom', cursor=Qt.CursorShape.SizeVerCursor),
    ]
    popup._info_size_grip = QSizeGrip(popup)
    popup._info_size_grip.setFixedSize(_INFO_POPUP_SIZE_GRIP_SIZE, _INFO_POPUP_SIZE_GRIP_SIZE)
    popup._info_size_grip.show()
    _info_popup_update_resize_grips(popup)
    _info_popup_raise_resize_grips(popup)


def _info_popup_update_resize_grips(popup):
    grips = getattr(popup, '_info_resize_grips', None)
    if not grips:
        return
    w, h = popup.width(), popup.height()
    if w < 20 or h < 20:
        return
    cs = _INFO_POPUP_CORNER_GRIP_SIZE
    et = _INFO_POPUP_EDGE_GRIP_THICKNESS
    tb = _INFO_POPUP_TITLE_BAR_HEIGHT
    sg = _INFO_POPUP_SIZE_GRIP_SIZE
    for g in grips:
        corner = getattr(g, '_info_grip_corner', None)
        edge = getattr(g, '_info_grip_edge', None)
        if corner == 'tl':
            g.setGeometry(0, 0, cs, cs)
        elif corner == 'tr':
            g.setGeometry(w - cs, 0, cs, cs)
        elif corner == 'bl':
            g.setGeometry(0, h - cs, cs, cs)
        elif edge == 'left':
            g.setGeometry(0, tb, et, max(cs, h - tb))
        elif edge == 'right':
            g.setGeometry(w - et, tb, et, max(cs, h - tb))
        elif edge == 'bottom':
            g.setGeometry(cs, h - et, max(cs, w - cs - sg), et)
    size_grip = getattr(popup, '_info_size_grip', None)
    if size_grip is not None:
        size_grip.setGeometry(w - sg, h - sg, sg, sg)


def _info_popup_raise_resize_grips(popup):
    for g in getattr(popup, '_info_resize_grips', ()) or ():
        if g is not None:
            g.show()
            g.raise_()
    size_grip = getattr(popup, '_info_size_grip', None)
    if size_grip is not None:
        size_grip.show()
        size_grip.raise_()


class LinkableTextEdit(QTextEdit):
    """Custom QTextEdit that handles link clicks and shows hand cursor when hovering links.
    The viewport (not the widget) receives mouse events over the text, so we use an event filter on the viewport."""
    def __init__(self, parent=None):
        super().__init__(parent)
        # QAbstractScrollArea/QFrame: NoFrame alone can still leave a sunken native edge (~bg_hover); Plain removes it.
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFrameShadow(QFrame.Shadow.Plain)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        # Install filter on viewport once it's ready (viewport may be created during layout)
        def _install_viewport_filter():
            vp = self.viewport()
            if vp:
                vp.installEventFilter(self)
        QTimer.singleShot(0, _install_viewport_filter)

    def eventFilter(self, obj, event):
        if obj is self.viewport():
            if event.type() == QEvent.Type.MouseMove:
                pos = event.pos()
                # Try anchorAt (viewport coords); fallback to cursor charFormat.isAnchor()
                over_link = bool(self.anchorAt(pos))
                if not over_link:
                    try:
                        cursor = self.cursorForPosition(pos)
                        over_link = cursor.charFormat().isAnchor()
                    except Exception:
                        pass
                vp = self.viewport()
                if over_link:
                    vp.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    vp.setCursor(Qt.CursorShape.IBeamCursor)
            elif event.type() == QEvent.Type.Leave:
                self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Get the position relative to the document (viewport receives events; pos may be widget coords here)
            pos = event.pos()
            anchor = self.anchorAt(pos)
            if anchor:
                # Open the link in the default browser using webbrowser module
                import webbrowser
                try:
                    webbrowser.open(anchor)
                    event.accept()
                    return
                except Exception:
                    # Fallback to QDesktopServices if webbrowser fails
                    QDesktopServices.openUrl(QUrl(anchor))
                    event.accept()
                    return
            else:
                self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if isinstance(event, QKeyEvent) and event.matches(QKeySequence.StandardKey.Copy):
            if self.textCursor().hasSelection():
                self.copy()
                event.accept()
                return
        if isinstance(event, QKeyEvent) and event.matches(QKeySequence.StandardKey.SelectAll):
            self.selectAll()
            event.accept()
            return
        super().keyPressEvent(event)
    
    def _palette_for_context_menu(self):
        """Resolve theme palette (album/artist popups may be Tool windows with _main_window on an ancestor)."""
        w = self
        while w is not None:
            if hasattr(w, "get_palette"):
                try:
                    p = w.get_palette()
                    if p and isinstance(p, dict):
                        return p
                except Exception:
                    pass
            mw = getattr(w, "_main_window", None)
            if mw is not None and hasattr(mw, "get_palette"):
                try:
                    p = mw.get_palette()
                    if p and isinstance(p, dict):
                        return p
                except Exception:
                    pass
            try:
                w = w.parent()
            except Exception:
                break
        return _get_palette_from_widget(self)

    def _apply_context_menu_theme(self, menu):
        p = self._palette_for_context_menu()
        app = QApplication.instance()
        accent = (p or {}).get("accent", "#4a90e2")
        text_on_accent = "#ffffff" if _hex_luminance(accent) <= 0.5 else "#1e1e1e"
        if app and app.style():
            menu.setStyle(app.style())
            try:
                from modules.player_window import MenuIconTintStyle

                app.setProperty(MenuIconTintStyle._MENU_TEXT_ON_ACCENT_PROP, text_on_accent)
            except Exception:
                pass
        if theme_menu_stylesheet and p:
            menu.setStyleSheet(theme_menu_stylesheet(p))
        elif p:
            bg = p.get("bg_main", "#2b2b2b")
            fg = p.get("text_primary", "#e0e0e0")
            disabled = p.get("text_disabled", "#666666")
            border = p.get("border", "#3a3a3a")
            menu.setStyleSheet(f"""
                QMenu {{ background-color: {bg}; color: {fg}; border: 1px solid {accent}; border-radius: 4px; padding: 4px; }}
                QMenu::item {{ padding: 6px 20px 6px 30px; border-radius: 2px; color: {fg}; background-color: transparent; }}
                QMenu::item:selected {{ background-color: {accent}; color: {text_on_accent}; }}
                QMenu::item:disabled {{ color: {disabled}; }}
                QMenu::separator {{ height: 1px; background-color: {border}; margin: 4px 8px; }}
            """)
        self._apply_themed_icons_to_text_context_menu(menu)

    def _apply_themed_icons_to_text_context_menu(self, menu):
        """Replace menu icons with theme-colored icons (idle + hover contrast via MenuIconTintStyle)."""
        if not HAS_QT_AWESOME:
            return
        p = self._palette_for_context_menu()
        icon_color = p.get("icon_default", p.get("text_primary", "#e0e0e0"))

        def _set_icon(action, *icon_names):
            if action is None:
                return
            for name in icon_names:
                try:
                    icon = get_icon(name, color=icon_color)
                except Exception:
                    icon = None
                if icon is not None and not icon.isNull():
                    action.setIcon(icon)
                    return

        for action in menu.actions():
            if action.isSeparator():
                continue
            text = (action.text() or "").strip().lower().replace("&", "")
            if text == "copy":
                _set_icon(action, "copy", "mdi.content-copy", "mdi6.content-copy")
            elif text == "select all":
                _set_icon(action, "mdi.select-all", "fa.select-all", "border-all")
            elif "open in browser" in text:
                _set_icon(action, "external-link-alt", "fa5.external-link-alt", "mdi.open-in-new")
            elif "copy link" in text or "link location" in text:
                _set_icon(action, "link", "mdi.link", "fa5.link")

    def _build_text_context_menu(self, event):
        """Build a read-only text context menu without calling copy/selectAll slots."""
        menu = QMenu(self)
        has_selection = self.textCursor().hasSelection()
        anchor = self.anchorAt(event.pos())

        copy_action = menu.addAction("Copy")
        copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        copy_action.setEnabled(has_selection)
        copy_action.triggered.connect(self.copy)

        if anchor:
            open_action = menu.addAction("Open in browser")
            open_action.triggered.connect(lambda _checked=False, u=anchor: self._open_link(u))
            menu.addSeparator()
            copy_link_action = menu.addAction("Copy link location")
            copy_link_action.triggered.connect(lambda _checked=False, u=anchor: self._copy_link(u))

        select_all_action = menu.addAction("Select All")
        select_all_action.setShortcut(QKeySequence.StandardKey.SelectAll)
        select_all_action.triggered.connect(self.selectAll)

        return menu

    def contextMenuEvent(self, event):
        """Themed context menu (Copy / Select All / link actions) for album & track info popups."""
        menu = self._build_text_context_menu(event)
        self._apply_context_menu_theme(menu)
        menu.exec(event.globalPos())
        event.accept()
    
    def _open_link(self, url):
        """Open link in browser"""
        import webbrowser
        try:
            webbrowser.open(url)
        except Exception:
            # Fallback to QDesktopServices if webbrowser fails
            QDesktopServices.openUrl(QUrl(url))
    
    def _copy_link(self, url):
        """Copy link to clipboard"""
        clipboard = QApplication.clipboard()
        clipboard.setText(url)

_POPUP_TEXT_MAX_CHARS = 20000  # hard cap so a runaway description can't stall text layout
_MAX_COMBINING_MARKS_PER_BASE = 2  # keep legit accents (é, ñ); drop "Zalgo" stacks beyond this


def _sanitize_popup_text(text):
    """Strip pathological combining-mark stacks ("Zalgo") and cap length for info popups.

    Normal accented text keeps up to a couple of combining marks per base character; anything beyond
    that is decoration that renders as vertical streaks and stalls Qt's text layout. This only touches
    display text, never the underlying metadata we store. Cheap to run on normal pages (a single pass)
    and bounded for pathological ones.
    """
    if not text or not isinstance(text, str):
        return text
    # Fast path: if there are no combining marks and the text is short, return as-is.
    if len(text) <= _POPUP_TEXT_MAX_CHARS and not any(unicodedata.combining(ch) for ch in text):
        return text
    out = []
    run = 0
    for ch in text:
        if unicodedata.combining(ch):
            if run < _MAX_COMBINING_MARKS_PER_BASE:
                out.append(ch)
                run += 1
            # else: drop the excess stacked mark
        else:
            out.append(ch)
            run = 0
        if len(out) >= _POPUP_TEXT_MAX_CHARS:
            out.append("\u2026")  # ellipsis to signal truncation
            break
    return "".join(out)


class TrackInfoPopup(QWidget):
    """Custom popup widget for displaying track info on click - more responsive than tooltips"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._palette_host = None
        p = parent
        while p is not None:
            if hasattr(p, "get_palette"):
                self._palette_host = p
                break
            alt = getattr(p, "_image_viewer_parent_window", None)
            if alt is not None and hasattr(alt, "get_palette"):
                self._palette_host = alt
                break
            try:
                p = p.parent()
            except Exception:
                break
        # Remove BypassWindowManagerHint to allow resizing, keep FramelessWindowHint for custom appearance
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        
        # Track dragging state
        self._dragging = False
        self._drag_start_pos = QPoint()
        # Tab-button drag: press position so we can distinguish drag vs click
        self._tab_drag_press_global = None
        self._tab_drag_threshold = 5
        self._resizing = False
        self._resize_start_pos = QPoint()
        self._resize_start_geometry = QRect()
        
        # Main container (store for theme refresh)
        self._track_info_container = QFrame(self)
        container = self._track_info_container
        container.setObjectName("trackInfoContainer")
        container.setStyleSheet("""
            QFrame#trackInfoContainer {
                background-color: #2b2b2b;
                border: 1px solid #444;
                border-radius: 6px;
            }
        """)
        
        # Title bar with title and close button (make it draggable)
        title_bar = QFrame(container)
        title_bar.setObjectName("titleBar")
        title_bar.setFixedHeight(28)
        title_bar.setStyleSheet("""
            QFrame#titleBar {
                background-color: #3a3a3a;
                border: none;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }
        """)
        # Make title bar draggable
        title_bar.mousePressEvent = self._title_bar_mouse_press
        title_bar.mouseMoveEvent = self._title_bar_mouse_move
        title_bar.mouseReleaseEvent = self._title_bar_mouse_release
        self._title_bar = title_bar  # Store reference for event handlers
        title_bar_layout = QHBoxLayout(title_bar)
        title_bar_layout.setContentsMargins(3, 2, 2, 2)  # Tighter top so tab row and its bottom border are visible
        title_bar_layout.setSpacing(0)
        
        # Tab row (in title bar; shown instead of title when Supported by exists)
        self._tab_row = QWidget(title_bar)
        tab_row_layout = QHBoxLayout(self._tab_row)
        tab_row_layout.setContentsMargins(0, 0, 0, 0)
        tab_row_layout.setSpacing(8)
        self._album_info_btn = QPushButton("Album Info", self._tab_row)
        self._album_info_btn.setCheckable(True)
        self._album_info_btn.setChecked(True)
        self._album_info_btn.setMinimumHeight(22)
        self._album_info_btn.setMaximumHeight(22)
        self._album_info_btn.setFixedWidth(90)
        self._album_info_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._album_info_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._supported_by_btn = QPushButton("Supported by", self._tab_row)
        self._supported_by_btn.setCheckable(True)
        self._supported_by_btn.setMinimumHeight(22)
        self._supported_by_btn.setMaximumHeight(22)
        self._supported_by_btn.setFixedWidth(108)
        self._supported_by_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._supported_by_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        tab_row_layout.addWidget(self._album_info_btn)
        tab_row_layout.addWidget(self._supported_by_btn)
        tab_row_layout.addStretch()
        self._tab_row.setFixedHeight(25)
        self._tab_row.setVisible(False)
        title_bar_layout.addWidget(self._tab_row)
        
        # Title label (shown when only Album Info; hidden when tabs are visible)
        self.title_label = QLabel("Info", title_bar)
        self.title_label.setStyleSheet("""
            QLabel {
                color: #e0e0e0;
                font-size: 12px;
                font-weight: bold;
                background-color: transparent;
                border: none;
            }
        """)
        title_bar_layout.addWidget(self.title_label)
        title_bar_layout.addStretch(1)
        
        # Close button
        close_btn = QPushButton(title_bar)
        close_btn.setFixedSize(20, 20)
        close_btn.setToolTip("Close")
        close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                border: none;
                color: #e0e0e0;
                font-size: 14px;
            }
            QPushButton:focus {
                outline: none;
                border: none;
                background-color: transparent;
                color: #e0e0e0;
            }
            QPushButton:focus[keyboardFocus="true"] {
                outline: none;
                border: 2px solid #4a90e2;
                border-radius: 3px;
                color: #e0e0e0;
            }
            QPushButton:hover {
                background-color: #ff4444;
                border-radius: 3px;
                color: #ffffff;
            }
            QPushButton:hover:focus, QPushButton:focus:hover {
                outline: none;
                border: none;
                background-color: #ff4444;
                border-radius: 3px;
                color: #ffffff;
            }
            QPushButton:hover:focus[keyboardFocus="true"], QPushButton:focus:hover[keyboardFocus="true"] {
                outline: none;
                border: 2px solid #4a90e2;
                border-radius: 3px;
                background-color: #ff4444;
                color: #ffffff;
            }
            QPushButton:pressed {
                background-color: #e63b3b;
                color: #ffffff;
            }
            QPushButton:pressed:focus, QPushButton:focus:pressed {
                outline: none;
                border: none;
                background-color: #e63b3b;
                color: #ffffff;
            }
            QPushButton:pressed:focus[keyboardFocus="true"], QPushButton:focus:pressed[keyboardFocus="true"] {
                outline: none;
                border: 2px solid #4a90e2;
                border-radius: 3px;
                background-color: #e63b3b;
                color: #ffffff;
            }
        """)
        if HAS_QT_AWESOME:
            try:
                icon = get_icon('close', color='#e0e0e0')
                if icon:
                    close_btn.setIcon(icon)
                    close_btn.setIconSize(QSize(14, 14))
                else:
                    close_btn.setText("×")
            except:
                close_btn.setText("×")
        else:
            close_btn.setText("×")
        close_btn.clicked.connect(self.hide_popup)
        title_bar_layout.addWidget(close_btn)
        self._track_info_close_btn = close_btn  # Store for theme refresh
        # Ensure consistent red-hover close behavior regardless of theme
        self._track_info_close_btn.installEventFilter(self)
        
        # Main layout with title bar and content
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        container_layout.addWidget(title_bar)
        
        # Content area with padding
        content_widget = QWidget(container)
        self._content_widget = content_widget  # Store reference to prevent garbage collection
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(8, 4, 8, 8)
        content_layout.setSpacing(4)
        
        # Add opacity effect for fade-in animation
        self._content_opacity_effect = QGraphicsOpacityEffect(content_widget)
        self._content_opacity_effect.setOpacity(0.0)  # Start transparent
        content_widget.setGraphicsEffect(self._content_opacity_effect)
        
        # Use custom QTextEdit for better text formatting and scrolling with link support
        self.info_label = LinkableTextEdit(content_widget)
        self.info_label.setReadOnly(True)
        self.info_label.setFrameShape(QFrame.Shape.NoFrame)
        self.info_label.setFrameShadow(QFrame.Shadow.Plain)
        # Allow QTextEdit to expand with window resize (remove fixed max height when resizable)
        self.info_label.setMinimumHeight(50)  # Minimum height
        self.info_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.info_label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Set size policy to allow expansion
        self.info_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Enable text interaction to allow link clicking (even when read-only)
        self.info_label.document().setDocumentMargin(0)
        # Apply scrollbar styling matching regular mode tracklist
        scrollbar_stylesheet = """
            QTextEdit {
                color: #e0e0e0;
                background-color: transparent;
                font-size: 11px;
                line-height: 1.4;
                border: none;
                padding: 0px;
            }
            QScrollBar:vertical {
                background-color: #2b2b2b;
                width: 10px;
                margin: 0px;
                border: none;
            }
            QScrollBar::handle:vertical {
                background-color: #4a4a4a;
                min-height: 24px;
                border-radius: 2px;
                margin: 2px 3px;
            }
            QScrollBar::handle:vertical:hover {
                background-color: #5a5a5a;
                margin: 2px 2px;
                border-radius: 3px;
            }
            QScrollBar::handle:vertical:pressed {
                background-color: #6a6a6a;
            }
            QScrollBar::add-line:vertical {
                height: 0px;
                subcontrol-position: bottom;
                subcontrol-origin: margin;
            }
            QScrollBar::sub-line:vertical {
                height: 0px;
                subcontrol-position: top;
                subcontrol-origin: margin;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: none;
            }
        """
        self.info_label.setStyleSheet(scrollbar_stylesheet)
        # Stacked content (tab row lives in title bar when Supported by exists)
        self._content_stack = QStackedWidget(content_widget)
        self._content_stack.setFrameShape(QFrame.Shape.NoFrame)
        self._content_stack.setFrameShadow(QFrame.Shadow.Plain)
        tab0 = QWidget()
        tab0_layout = QVBoxLayout(tab0)
        tab0_layout.setContentsMargins(0, 6, 0, 0)  # Small top padding below title bar
        tab0_layout.addWidget(self.info_label)
        self._content_stack.addWidget(tab0)
        self._supported_by_label = None  # QTextBrowser for second page, created when needed (opens links in default browser)
        self._supported_by_tab_index = None  # 1 when second page exists
        self._supported_by_page = None  # widget to remove from stack when hiding Supported by
        content_layout.addWidget(self._content_stack)

        def _on_album_info_clicked():
            self._content_stack.setCurrentIndex(0)
            self._album_info_btn.setChecked(True)
            self._supported_by_btn.setChecked(False)
            QTimer.singleShot(0, self._focus_track_info_for_interaction)

        def _on_supported_by_clicked():
            self._content_stack.setCurrentIndex(1)
            self._supported_by_btn.setChecked(True)
            self._album_info_btn.setChecked(False)
            QTimer.singleShot(0, self._focus_track_info_for_interaction)

        self._album_info_btn.clicked.connect(_on_album_info_clicked)
        self._supported_by_btn.clicked.connect(_on_supported_by_clicked)
        # Allow dragging the popup by dragging on the tab buttons (without triggering a tab switch)
        self._album_info_btn.installEventFilter(self)
        self._supported_by_btn.installEventFilter(self)
        
        container_layout.addWidget(content_widget)
        
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)
        
        # Store container reference for event filtering
        self._container = container
        
        # Install event filter on container to handle resize cursor and forwarding
        container.installEventFilter(self)
        
        # Set minimum size for resizing
        self.setMinimumSize(200, 100)
        
        self.hide()
        self._hide_timer = None
        self._focus_return_widget = None  # QListWidget (etc.) to refocus when parent is main window (detached playlist)
        self._current_text = None  # Store original text for comparison
        self._resize_edge = None  # Track which edge is being resized
        self._fade_animation = None  # Store fade animation reference
        self._fade_timers = []  # Track fade step timers to cancel them if needed
        self._is_fading = False  # Flag to track if fade is in progress

        _esc_track = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        _esc_track.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        _esc_track.activated.connect(self.hide_popup)
        install_info_popup_copy_shortcut(self)
        
        self._apply_track_info_theme_styles()
        _info_popup_create_resize_grips(self)
    
    def _apply_track_info_theme_styles(self):
        """Apply current theme palette to track info popup (container, title bar, labels, buttons).
        Use _get_palette_for_delegate so when parent is nano window (no get_palette), we use
        parent_window.get_palette() and the popup follows the main window theme."""
        p = _get_palette_for_delegate(self)
        if not p:
            return
        bg_main = p.get("bg_main", "#2b2b2b")
        bg_hover = p.get("bg_hover", "#3a3a3a")
        bg_pressed = p.get("bg_pressed", "#4a4a4a")
        text_primary = p.get("text_primary", "#e0e0e0")
        icon_color = p.get("icon_default", "#e0e0e0")
        accent = p.get("accent", "#4a90e2") or "#4a90e2"
        border = _themed_panel_outline(bg_main)
        if getattr(self, "_container", None):
            self._container.setStyleSheet(f"""
                QFrame#trackInfoContainer {{
                    background-color: {bg_main};
                    border: 1px solid {border};
                    border-radius: 6px;
                }}
            """)
        if getattr(self, "_title_bar", None):
            self._title_bar.setStyleSheet(f"""
                QFrame#titleBar {{
                    background-color: {bg_main};
                    border: none;
                    border-top-left-radius: 6px;
                    border-top-right-radius: 6px;
                }}
            """)
        if getattr(self, "title_label", None):
            self.title_label.setStyleSheet(f"""
                QLabel {{
                    color: {text_primary};
                    font-size: 12px;
                    font-weight: bold;
                    background-color: transparent;
                    border: none;
                }}
            """)
        if getattr(self, "_track_info_close_btn", None):
            btn = self._track_info_close_btn
            # Base color follows theme; hover is always red background with white icon/text.
            # Focus ring only when keyboardFocus is true (Tab/Backtab), not on activateWindow/mouse focus.
            btn.setStyleSheet(f"""
                QPushButton {{ background-color: transparent; border: none; color: {text_primary}; font-size: 14px; }}
                QPushButton:focus {{ outline: none; border: none; background-color: transparent; color: {text_primary}; }}
                QPushButton:focus[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; color: {text_primary}; }}
                QPushButton:hover {{ background-color: #ff4444; border-radius: 3px; color: #ffffff; }}
                QPushButton:hover:focus, QPushButton:focus:hover {{ outline: none; border: none; background-color: #ff4444; border-radius: 3px; color: #ffffff; }}
                QPushButton:hover:focus[keyboardFocus="true"], QPushButton:focus:hover[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; background-color: #ff4444; color: #ffffff; }}
                QPushButton:pressed {{ background-color: #e63b3b; color: #ffffff; }}
                QPushButton:pressed:focus, QPushButton:focus:pressed {{ outline: none; border: none; background-color: #e63b3b; color: #ffffff; }}
                QPushButton:pressed:focus[keyboardFocus="true"], QPushButton:focus:pressed[keyboardFocus="true"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; background-color: #e63b3b; color: #ffffff; }}
            """)
            self._track_info_close_icon_color = icon_color
            if HAS_QT_AWESOME:
                try:
                    icon = get_icon("close", color=icon_color)
                    if icon:
                        btn.setIcon(icon)
                except Exception:
                    pass
        # Style tab row buttons: invisible 1px border in idle so size doesn't change on hover/active
        if getattr(self, "_album_info_btn", None) and getattr(self, "_supported_by_btn", None):
            album_track_style = f"""
                QPushButton {{
                    background-color: transparent;
                    color: {text_primary};
                    border: 1px solid {bg_main};
                    border-radius: 3px;
                    font-size: 12px;
                    padding: 4px 8px;
                    min-width: 28px;
                    min-height: 15px;
                    outline: none;
                }}
                QPushButton:hover {{
                    background-color: transparent;
                    border: 1px solid {accent};
                    border-radius: 3px;
                }}
                QPushButton:focus {{ outline: none; border: 1px solid {bg_main}; }}
                QPushButton:pressed {{ border: 1px solid {accent}; border-radius: 3px; }}
                QPushButton:checked {{
                    color: {accent};
                    background-color: transparent;
                    border: 1px solid {accent};
                    border-radius: 3px;
                }}
                QPushButton:checked:hover {{
                    color: {accent};
                    background-color: transparent;
                    border: 1px solid {accent};
                    border-radius: 3px;
                }}
            """
            self._album_info_btn.setStyleSheet(album_track_style)
            self._supported_by_btn.setStyleSheet(album_track_style)
        if getattr(self, "_content_stack", None):
            # Stack pane: match content background
            self._content_stack.setStyleSheet(f"QStackedWidget {{ background-color: {bg_main}; border: none; }}")
        if getattr(self, "info_label", None):
            # Scrollbar: track = bg_main; handle uses theme accent for idle and hover (same as playlist sidebar)
            accent = p.get("accent", "#4a4a4a")
            scroll_handle = accent
            scroll_handle_hover = p.get("accent_hover", accent)
            scroll_handle_pressed = accent
            self.info_label.setStyleSheet(f"""
                QTextEdit {{ color: {text_primary}; background-color: transparent; font-size: 11px; line-height: 1.4; border: none; padding: 0px; }}
                QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }}
                QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }}
                QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }}
                QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }}
                QScrollBar::add-line:vertical {{ height: 0px; subcontrol-position: bottom; subcontrol-origin: margin; }}
                QScrollBar::sub-line:vertical {{ height: 0px; subcontrol-position: top; subcontrol-origin: margin; }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            """)
        if getattr(self, "_supported_by_label", None):
            sb = self._supported_by_label
            vbar = sb.verticalScrollBar()
            scroll_val = vbar.value() if vbar else 0
            # Use same stylesheet as Album Info tab (info_label) so scrollbar and content area match exactly
            accent = p.get("accent", "#4a4a4a")
            scroll_handle = accent
            scroll_handle_hover = p.get("accent_hover", accent)
            scroll_handle_pressed = accent
            same_stylesheet = f"""
                QTextEdit {{ color: {text_primary}; background-color: transparent; font-size: 11px; line-height: 1.4; border: none; padding: 0px; }}
                QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }}
                QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }}
                QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }}
                QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }}
                QScrollBar::add-line:vertical {{ height: 0px; subcontrol-position: bottom; subcontrol-origin: margin; }}
                QScrollBar::sub-line:vertical {{ height: 0px; subcontrol-position: top; subcontrol-origin: margin; }}
                QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            """
            sb.setStyleSheet(same_stylesheet)
            if vbar and scroll_val > 0:
                vbar.setValue(scroll_val)
    
    def showEvent(self, event):
        super().showEvent(event)
        self._apply_track_info_theme_styles()
    
    @staticmethod
    def _extract_links_and_format_info(html_text, header_color=None, link_color=None):
        """Extract links from HTML before stripping tags, return (formatted_text, link_map).
        header_color and link_color are optional theme colors (e.g. accent so album theme color is used) for headers and links."""
        header_color = header_color or "#e0e0e0"
        link_color = link_color or "#4a9eff"
        # Defang pathological text (e.g. "Zalgo" descriptions built from thousands of stacked
        # combining marks). Left untouched, these render as vertical streaks and stall the popup's
        # text layout. Runs in the same shared path as every info popup so the protection is reusable.
        html_text = _sanitize_popup_text(html_text)
        # Replace <br> and <br/> with newlines first
        html_text = html_text.replace('<br>', '\n').replace('<br/>', '\n').replace('<BR>', '\n').replace('<BR/>', '\n')
        
        link_map = {}  # Maps link text to URL
        
        # Find all <a> tags with href attributes - improved pattern to handle more variations
        def extract_link(match):
            # Try to get href from different group positions
            href = None
            link_text = ''
            
            # Pattern has groups: (href with quotes), (text with quotes), (href without quotes), (text without quotes)
            if match.lastindex >= 1 and match.group(1):
                href = match.group(1)
                if match.lastindex >= 2:
                    link_text = match.group(2)
            elif match.lastindex >= 3 and match.group(3):
                href = match.group(3)
                if match.lastindex >= 4:
                    link_text = match.group(4)
            
            if href and link_text:
                # Normalize href (add https:// if missing)
                href = href.strip()
                if not href.startswith('http://') and not href.startswith('https://'):
                    href = 'https://' + href
                # Normalize link text (strip and collapse whitespace)
                normalized_text = re.sub(r'\s+', ' ', link_text.strip())
                link_map[normalized_text] = href
                return normalized_text  # Replace <a> tag with just the text
            return match.group(0)
        
        # Improved pattern to match <a> tags with various formats:
        # <a href="url">text</a>, <a href='url'>text</a>, <a href=url>text</a>
        # Also handles cases where href might have spaces or other attributes
        link_pattern = r'<a\s+[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*?>([^<]*)</a>|<a\s+[^>]*?href\s*=\s*([^\s>]+)[^>]*?>([^<]*)</a>'
        formatted_text = re.sub(link_pattern, extract_link, html_text, flags=re.IGNORECASE | re.DOTALL)
        
        # Remove other HTML tags but preserve text
        formatted_text = re.sub(r'<[^>]+>', '', formatted_text)
        # Clean up multiple newlines
        formatted_text = re.sub(r'\n{3,}', '\n\n', formatted_text)
        formatted_text = formatted_text.strip()
        
        return formatted_text, link_map

    def _set_supported_by_tab(self, html_content=None):
        """Show or hide the 'Supported by' tab. html_content: raw HTML from .collected-by.tralbum.collectors, or None to hide."""
        stack = getattr(self, '_content_stack', None)
        if not stack:
            return
        if html_content and str(html_content).strip():
            if self._supported_by_tab_index is None:
                # Create second page and show tab row (playlist-style buttons)
                sb_widget = QWidget()
                sb_layout = QVBoxLayout(sb_widget)
                sb_layout.setContentsMargins(0, 6, 0, 0)  # Top padding below title bar
                self._supported_by_label = QTextBrowser(sb_widget)
                self._supported_by_label.setOpenExternalLinks(True)
                self._supported_by_label.setReadOnly(True)
                self._supported_by_label.setFrameShape(QFrame.Shape.NoFrame)
                self._supported_by_label.setFrameShadow(QFrame.Shadow.Plain)
                self._supported_by_label.setMinimumHeight(50)
                self._supported_by_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
                self._supported_by_label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                self._supported_by_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                self._supported_by_label.setTextInteractionFlags(
                    Qt.TextInteractionFlag.LinksAccessibleByMouse
                    | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
                    | Qt.TextInteractionFlag.TextSelectableByMouse
                )
                self._supported_by_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self._supported_by_label.document().setDocumentMargin(0)
                sb_layout.addWidget(self._supported_by_label)
                self._content_stack.addWidget(sb_widget)
                self._supported_by_page = sb_widget
                self._supported_by_tab_index = 1
                self._tab_row.setVisible(True)
                if getattr(self, "title_label", None):
                    self.title_label.setVisible(False)
                self._album_info_btn.setChecked(True)
                self._supported_by_btn.setChecked(False)
                self._apply_track_info_theme_styles()  # Apply same scrollbar/content style as Album Info immediately
            # Only setHtml when content changed, so we don't reset scroll position when update_content is called repeatedly
            if getattr(self, "_supported_by_html_last", None) == html_content:
                return
            self._supported_by_html_last = html_content
            # Convert to text-only list: usernames only for non-comment, username + comment for comments (no images)
            simple_html = _supported_by_html_to_simple_list(html_content)
            if not simple_html.strip():
                simple_html = "<p>Unable to parse supporters.</p>"
            # Wrap with theme colors; content is already minimal (no images)
            p = _get_palette_from_widget(self)
            text_primary = p.get("text_primary", "#e0e0e0") if p else "#e0e0e0"
            link_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
            header_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
            style = (
                f"body {{ color: {text_primary}; font-size: 11px; line-height: 1.4; margin: 0; padding: 0; }} "
                f"a {{ color: {link_color}; text-decoration: underline; }} "
                "p { margin: 0 0 8px 0; } "
                "p:last-child { margin-bottom: 0; } "
                f".support-header {{ color: {header_color}; font-size: 14px; font-weight: bold; margin-bottom: 10px; margin-top: 0px; }} "
                ".support-header strong { font-weight: bold; } "
            )
            wrapped = f'<html><head><style>{style}</style></head><body><div class="supported-by">{simple_html}</div></body></html>'
            self._supported_by_label.setHtml(wrapped)
        else:
            if self._supported_by_tab_index is not None and getattr(self, "_supported_by_page", None) is not None:
                self._content_stack.removeWidget(self._supported_by_page)
                self._supported_by_page = None
                self._supported_by_label = None
                self._supported_by_tab_index = None
            self._supported_by_html_last = None
            has_tabs = self._content_stack.count() > 1
            self._tab_row.setVisible(has_tabs)
            if getattr(self, "title_label", None):
                self.title_label.setVisible(not has_tabs)

    def _refresh_track_header_from_main_window(self):
        """Read the current track title from the active player widget."""
        host = getattr(self, "_palette_host", None) or (
            self.window() if hasattr(self, "window") and callable(self.window) else None
        )
        title = None
        if host:
            for attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
                w = getattr(host, attr, None)
                if w and getattr(w, "_current_track_title", None):
                    title = w._current_track_title
                    break
            if not title:
                nano = getattr(host, "nano_player_window", None)
                if nano and getattr(nano, "_current_track_title", None):
                    title = nano._current_track_title
        self._track_header_title = title

    def _set_content_from_formatted(self, text, title="Info", track_name=None):
        """Build and set HTML content from formatted text (uses self._link_map). Used by show_info and update_content."""
        import re as re_module
        if track_name is not None:
            self._track_header_title = (track_name or "").strip() or None
        else:
            self._refresh_track_header_from_main_window()
        p = _get_palette_from_widget(self)
        header_color = p.get("accent", "#e0e0e0") if p else "#e0e0e0"
        link_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
        self.title_label.setText(title)
        link_map = getattr(self, "_link_map", None) or {}
        html_content = _build_track_info_html(
            text,
            getattr(self, "_track_header_title", None),
            link_map,
            header_color,
            link_color,
        )
        normalized_text = re_module.sub(
            r"\s+", " ", html.unescape(text).replace("&nbsp;", " ").replace("&nbsp", " ").strip()
        )
        self._current_text = normalized_text
        self.info_label.setHtml(html_content)

    def update_content(self, formatted_text, link_map, title="Info", supported_by_html=None, track_name=None):
        """Update popup content and theme in place (e.g. when player URL changes). Does not move, resize, or re-show.
        supported_by_html: optional raw HTML for 'Supported by' tab (from .collected-by.tralbum.collectors)."""
        if not formatted_text or not formatted_text.strip():
            return
        self._set_supported_by_tab(supported_by_html)
        # Normalize the same way as _set_content_from_formatted so we can skip setHtml when unchanged.
        # Skipping avoids resetting scroll position and selection (Album Info was "fighting" the user).
        import re as re_module
        normalized = re_module.sub(
            r'\s+', ' ',
            html.unescape(formatted_text).replace('&nbsp;', ' ').replace('&nbsp', ' ').strip()
        )
        if normalized == getattr(self, '_current_text', None):
            self._link_map = link_map or {}
            self._apply_track_info_theme_styles()
            return
        self._link_map = link_map or {}
        self._set_content_from_formatted(formatted_text, title, track_name=track_name)
        self._apply_track_info_theme_styles()

    def _focus_track_info_for_interaction(self):
        """Activate the tool window and focus the visible text area (Esc, scroll, selection, shortcuts)."""
        if not self.isVisible():
            return
        try:
            had = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            if had:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            self.raise_()
            self.activateWindow()
            target = self.info_label
            stack = getattr(self, "_content_stack", None)
            if stack is not None:
                sb_idx = getattr(self, "_supported_by_tab_index", None)
                if stack.currentIndex() == 1 and sb_idx == 1 and getattr(self, "_supported_by_label", None):
                    target = self._supported_by_label
            if target is not None:
                target.setFocus(Qt.FocusReason.PopupFocusReason)
            if had:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        except RuntimeError:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        _info_popup_update_resize_grips(self)
        _info_popup_raise_resize_grips(self)

    def show_info(
        self,
        text,
        global_pos,
        title="Info",
        supported_by_html=None,
        focus_return_widget=None,
        keyboard_refocus_widget=None,
        track_name=None,
    ):
        """Show popup with track info at specified global position.
        supported_by_html: optional raw HTML for 'Supported by' tab (Album Info only; from .collected-by.tralbum.collectors).
        focus_return_widget: optional widget to focus after close (e.g. playlist tracklist when popup parent is main window).
        keyboard_refocus_widget: optional widget to refocus with Tab-style ring after close when opened via keyboard (e.g. nano info button).
        track_name: optional header title; when omitted, uses the playing track from the main player widget."""
        import re as re_module
        if not text or not text.strip():
            return
        self._focus_return_widget = focus_return_widget
        self._keyboard_refocus_widget = keyboard_refocus_widget
        self._set_supported_by_tab(supported_by_html)
        self._is_fading = False
        if hasattr(self, '_content_opacity_effect') and self._content_opacity_effect:
            self._content_opacity_effect.setOpacity(0.0)
        if hasattr(self, '_fade_animation') and self._fade_animation:
            try:
                self._fade_animation.stop()
            except Exception:
                pass
            self._fade_animation = None
        if hasattr(self, '_fade_timers'):
            self._fade_timers = []
        if not hasattr(self, '_link_map'):
            self._link_map = {}
        self._set_content_from_formatted(text, title, track_name=track_name)
        # Remove max width constraint to allow full window width
        self.info_label.setMaximumWidth(16777215)
        self.info_label.setMinimumHeight(0)
        self.info_label.setMaximumHeight(16777215)
        doc = self.info_label.document()
        doc.setDocumentMargin(0)
        doc.setTextWidth(-1)
        screen = QApplication.screenAt(global_pos) if hasattr(QApplication, 'screenAt') else QApplication.primaryScreen()
        if not screen:
            screen = QApplication.primaryScreen()
        screen_geom = screen.availableGeometry()
        fixed_width = min(250, screen_geom.width() - 100)
        x = global_pos.x() + 12
        y = global_pos.y() + 12
        if x + fixed_width > screen_geom.right():
            x = global_pos.x() - fixed_width - 12
        self.setFixedWidth(fixed_width)
        self.resize(fixed_width, 233)
        self.move(x, y)
        if hasattr(self, '_content_opacity_effect') and self._content_opacity_effect:
            self._content_opacity_effect.setOpacity(0.0)
        self.show()
        self.raise_()
        _info_popup_update_resize_grips(self)
        _info_popup_raise_resize_grips(self)
        QApplication.processEvents()
        QTimer.singleShot(0, self._focus_track_info_for_interaction)
        QTimer.singleShot(160, self._focus_track_info_for_interaction)
        
        # Now wait for the document to be fully laid out before resizing
        # This method will be called after the document finishes laying out
        def resize_after_layout():
            """Wait for document layout to complete, then resize to content"""
            doc = self.info_label.document()
            max_attempts = 20  # Maximum number of attempts to wait for layout
            attempt = 0
            last_height = 0
            stable_count = 0
            
            def check_and_resize():
                nonlocal attempt, last_height, stable_count
                attempt += 1
                
                # Before measuring, ensure QTextEdit has no height constraints
                # so the document can calculate its natural height
                self.info_label.setMinimumHeight(0)
                self.info_label.setMaximumHeight(16777215)
                # Temporarily remove fixed height if it was set
                if self.info_label.height() > 0 and self.info_label.height() < 1000:
                    # If there's a reasonable fixed height, temporarily resize to allow measurement
                    self.info_label.resize(self.info_label.width(), 1000)  # Large temporary height
                
                # Force layout update
                QApplication.processEvents()
                
                # Ensure document width matches the viewport width for accurate height calculation
                # The viewport width is the QTextEdit width minus scrollbar (if visible)
                viewport_width = self.info_label.viewport().width()
                if viewport_width <= 0:
                    # If viewport isn't ready yet, use the QTextEdit width minus a small margin for scrollbar
                    viewport_width = max(self.info_label.width() - 20, 300)  # Fallback width
                
                # Set document text width to match viewport for accurate height calculation
                doc.setTextWidth(viewport_width)
                doc.adjustSize()
                QApplication.processEvents()
                
                # Get current document height - this should be the natural height of the content
                current_height = int(doc.size().height())
                
                # Check if height has stabilized (same for 2 consecutive checks)
                if current_height == last_height and current_height > 0:
                    stable_count += 1
                else:
                    stable_count = 0
                
                last_height = current_height
                
                # If height is stable or we've tried enough times, proceed with resize
                if (stable_count >= 2 and current_height > 0) or attempt >= max_attempts:
                    
                    # Use the calculated height, or fallback to line-based calculation
                    ideal_content_height = current_height
                    
                    if ideal_content_height <= 0:
                        # Fallback: calculate based on line count and font metrics
                        font = self.info_label.font()
                        font.setPixelSize(11)  # Match the stylesheet font size
                        font_metrics = QFontMetrics(font)
                        line_height = font_metrics.height()
                        text_content = self.info_label.document().toPlainText() or (getattr(self, '_current_text', '') or '')
                        text_lines = [l for l in text_content.split('\n') if l.strip()]
                        line_count = max(len(text_lines), 1)
                        ideal_content_height = line_height * line_count
                    
                    # Cap at maximum content height
                    initial_max_content_height = 250
                    content_height = min(ideal_content_height, initial_max_content_height)
                    
                    # Use a smaller minimum height - only enforce if content is truly tiny
                    # This allows short content to be displayed at its natural height
                    min_content_height = 30  # Reduced from 50px to allow shorter content
                    content_height = max(content_height, min_content_height)
                    
                    # Double-check: if the document height seems too large, verify with actual content
                    # Sometimes the document includes extra spacing, so we can use the first block's height as a sanity check
                    if ideal_content_height > 100:
                        # For larger content, trust the document size
                        pass
                    else:
                        # For smaller content, make sure we're not adding unnecessary height
                        # The document size should be accurate for short content
                        pass
                    
                    # Set the QTextEdit's height to the calculated content height exactly
                    self.info_label.setFixedHeight(content_height)
                    QApplication.processEvents()
                    
                    # Calculate total popup height: title bar (28px) + content height + padding (8px top + 8px bottom = 16px)
                    title_bar_height = 28
                    content_padding = 16  # 8px top + 8px bottom
                    total_popup_height = title_bar_height + content_height + content_padding
                    # Enforce minimum initial height (233px) so popup is not too short
                    total_popup_height = max(total_popup_height, 233)
                    
                    # Set the popup's height to match the content exactly
                    self.setFixedHeight(total_popup_height)
                    QApplication.processEvents()
                    
                    # Re-position popup to ensure it stays on screen after resize
                    popup_width = self.width()
                    popup_height = self.height()
                    x = global_pos.x() + 12
                    y = global_pos.y() + 12
                    
                    # Ensure popup stays on screen
                    if x + popup_width > screen_geom.right():
                        x = global_pos.x() - popup_width - 12  # Show to the left instead
                    if y + popup_height > screen_geom.bottom():
                        y = global_pos.y() - popup_height - 12  # Show above instead
                    
                    self.move(x, y)
                    
                    # After showing, allow user to resize both width and height
                    def allow_resize():
                        # Remove fixed height by setting min/max to allow resizing
                        self.info_label.setMinimumHeight(50)  # Keep minimum
                        self.info_label.setMaximumHeight(16777215)  # Allow expansion
                        # For the popup, remove fixed width and height constraints to allow resizing
                        current_width = self.width()
                        current_height = self.height()
                        self.setMinimumWidth(200)  # Popup minimum width
                        self.setMinimumHeight(100)  # Popup minimum (title bar + padding + min content)
                        self.setMaximumWidth(16777215)  # Allow popup to be resized horizontally
                        self.setMaximumHeight(16777215)  # Allow popup to be resized vertically
                        # Resize to current size to "unlock" the fixed constraints
                        self.resize(current_width, current_height)
                        _info_popup_update_resize_grips(self)
                        _info_popup_raise_resize_grips(self)
                        
                        # Simulate a manual resize to trigger Qt's automatic document width update
                        # This is what happens when user manually resizes - Qt automatically updates the document
                        def trigger_resize():
                            # Do a tiny resize (1px wider) and back to trigger resize event
                            self.resize(current_width + 1, current_height)
                            QApplication.processEvents()
                            self.resize(current_width, current_height)
                            QApplication.processEvents()
                            
                            # Fade in the content after resize completes to hide the jumble effect
                            def fade_in_content():
                                # Only start fade if not already fading and effect exists
                                if not hasattr(self, '_is_fading') or self._is_fading:
                                    return
                                    
                                if hasattr(self, '_content_opacity_effect') and self._content_opacity_effect:
                                    # Mark that we're starting a fade
                                    self._is_fading = True
                                    
                                    # Use simple timer-based fade instead of QPropertyAnimation for reliability
                                    fade_steps = 10
                                    fade_duration = 200  # 200ms total
                                    step_delay = fade_duration // fade_steps
                                    current_step = 0
                                    
                                    def fade_step():
                                        nonlocal current_step
                                        # Check if fade was cancelled or effect no longer exists
                                        if not hasattr(self, '_is_fading') or not self._is_fading:
                                            return
                                        if not hasattr(self, '_content_opacity_effect') or not self._content_opacity_effect:
                                            self._is_fading = False
                                            return
                                        
                                        current_step += 1
                                        opacity = min(1.0, current_step / fade_steps)
                                        self._content_opacity_effect.setOpacity(opacity)
                                        
                                        if current_step < fade_steps:
                                            QTimer.singleShot(step_delay, fade_step)
                                        else:
                                            # Fade complete
                                            self._is_fading = False
                                    
                                    fade_step()
                            
                            QTimer.singleShot(10, fade_in_content)
                        
                        QTimer.singleShot(50, trigger_resize)
                    
                    QTimer.singleShot(100, allow_resize)
                else:
                    # Try again after a short delay
                    QTimer.singleShot(10, check_and_resize)
            
            # Start checking after a small initial delay to let the widget render
            QTimer.singleShot(10, check_and_resize)
        
        # Start the resize process after layout
        resize_after_layout()
    
    def eventFilter(self, obj, event):
        """Event filter to handle container resize events, tab-button drag, and close button hover icon color."""
        # Close button: force white icon on red hover background regardless of theme
        if obj is getattr(self, "_track_info_close_btn", None) and HAS_QT_AWESOME:
            if event.type() == QEvent.Type.Enter:
                try:
                    icon = get_icon("close", color="#ffffff")
                    if icon:
                        self._track_info_close_btn.setIcon(icon)
                        self._track_info_close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            elif event.type() == QEvent.Type.Leave:
                try:
                    icon_color = getattr(self, "_track_info_close_icon_color", "#e0e0e0")
                    icon = get_icon("close", color=icon_color)
                    if icon:
                        self._track_info_close_btn.setIcon(icon)
                        self._track_info_close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            return False

        # Tab buttons: allow drag-from-tab; only toggle tab on click (no significant move). Use grabMouse() so we get
        # release anywhere without an app-wide event filter (avoids performance impact).
        if obj in (getattr(self, '_album_info_btn', None), getattr(self, '_supported_by_btn', None)):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._tab_drag_press_global = event.globalPosition().toPoint()
                self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return False  # Let button get press (shows pressed state)
            if event.type() == QEvent.Type.MouseMove and self._tab_drag_press_global is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    move_dist = (event.globalPosition().toPoint() - self._tab_drag_press_global).manhattanLength()
                    if not self._dragging and move_dist > getattr(self, '_tab_drag_threshold', 5):
                        self._dragging = True
                        self.grabMouse()  # So release is delivered to us even when outside popup
                    if self._dragging:
                        self.move(event.globalPosition().toPoint() - self._drag_start_pos)
                        return True  # Consume so button doesn't process move
                return False
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if self._dragging:
                    self._dragging = False
                    self._tab_drag_press_global = None
                    self.releaseMouse()
                    return True  # Consume so button doesn't trigger clicked
                self._tab_drag_press_global = None
                return False
            return False
        
        # Handle container mouse events for resize cursor and forwarding
        if hasattr(self, '_container') and obj == self._container:
            if event.type() == QEvent.Type.MouseMove:
                # Update cursor based on position for resize indication
                margin = 8
                title_bar_height = 28  # Title bar height - exclude from resize detection
                container_rect = self._container.rect()
                pos = event.pos()
                
                # Don't show resize cursor on title bar (it's for dragging only)
                if pos.y() <= title_bar_height:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                # Check corners first (more specific checks before edge checks)
                elif pos.x() <= margin and pos.y() >= container_rect.height() - margin:
                    # Bottom-left corner (resize up-right)
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                elif pos.x() >= container_rect.width() - margin and pos.y() >= container_rect.height() - margin:
                    # Bottom-right corner (resize up-left)
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif pos.x() <= margin and pos.y() <= title_bar_height + margin:
                    # Top-left corner (below title bar, resize down-right)
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)
                elif pos.x() >= container_rect.width() - margin and pos.y() <= title_bar_height + margin:
                    # Top-right corner (below title bar, resize down-left)
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)
                # Check edges (only if not in a corner)
                elif pos.x() <= margin:
                    # Left edge
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                elif pos.x() >= container_rect.width() - margin:
                    # Right edge
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                elif pos.y() >= container_rect.height() - margin:
                    # Bottom edge
                    self.setCursor(Qt.CursorShape.SizeVerCursor)
                else:
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                
                # If resizing, forward to main widget's mouseMoveEvent
                if self._resizing:
                    # Convert container position to widget position (they should be the same since container fills widget)
                    widget_pos = QPointF(pos)  # Convert QPoint to QPointF
                    # Create a new mouse event with widget coordinates
                    widget_event = QMouseEvent(
                        event.type(),
                        widget_pos,
                        event.globalPosition(),
                        event.button(),
                        event.buttons(),
                        event.modifiers()
                    )
                    self.mouseMoveEvent(widget_event)
                    return True
                
                return False  # Let event continue
            
            elif event.type() == QEvent.Type.MouseButtonPress:
                # Check if click is in resize zone and forward to main widget
                margin = 8
                title_bar_height = 28  # Title bar height - exclude from resize detection
                container_rect = self._container.rect()
                pos = event.pos()
                
                # Check if in resize zone (exclude title bar area)
                in_resize_zone = ((pos.x() <= margin or pos.x() >= container_rect.width() - margin or
                                  pos.y() >= container_rect.height() - margin) and
                                 pos.y() > title_bar_height)  # Don't allow resize on title bar
                
                if in_resize_zone:
                    # Convert container position to widget position (they should be the same)
                    widget_pos = QPointF(pos)  # Convert QPoint to QPointF
                    # Create a new mouse event with widget coordinates
                    widget_event = QMouseEvent(
                        event.type(),
                        widget_pos,
                        event.globalPosition(),
                        event.button(),
                        event.buttons(),
                        event.modifiers()
                    )
                    self.mousePressEvent(widget_event)
                    return True
                
                return False  # Let event continue
            
            elif event.type() == QEvent.Type.MouseButtonRelease:
                if self._resizing:
                    # Convert container position to widget position
                    widget_pos = QPointF(event.pos())  # Convert QPoint to QPointF
                    # Create a new mouse event with widget coordinates
                    widget_event = QMouseEvent(
                        event.type(),
                        widget_pos,
                        event.globalPosition(),
                        event.button(),
                        event.buttons(),
                        event.modifiers()
                    )
                    self.mouseReleaseEvent(widget_event)
                    return True
                return False
        
        # Click-outside-to-close functionality removed - users can use the close button to close the popup
        return False  # Always let events pass through (don't call super() which might interfere)
    
    def enterEvent(self, event: QEnterEvent):
        """Like AlbumArtistSupportPopup: hovering activates the window so it can receive keys and shortcuts."""
        super().enterEvent(event)
        if self.isVisible() and _info_popup_should_hover_raise(self):
            self.raise_()
            self.activateWindow()
            # activateWindow() can move focus to the close button (wrong focus reason on some platforms),
            # which shows the keyboard ring even though the user only moved the mouse. Re-focus the text
            # area on the next tick unless the user intentionally Tab'd to the close button.
            def _restore_mouse_interaction_focus():
                if not self.isVisible():
                    return
                close = getattr(self, "_track_info_close_btn", None)
                fw = QApplication.focusWidget()
                if close is not None and fw is close and close.property("keyboardFocus") is True:
                    return
                self._focus_track_info_for_interaction()

            QTimer.singleShot(0, _restore_mouse_interaction_focus)

    def _title_bar_mouse_press(self, event):
        """Handle mouse press on title bar for dragging"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
    
    def _title_bar_mouse_move(self, event):
        """Handle mouse move on title bar for dragging"""
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_start_pos)
            event.accept()
    
    def _title_bar_mouse_release(self, event):
        """Handle mouse release on title bar"""
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
    
    def mousePressEvent(self, event):
        """Handle mouse press for resize detection"""
        if event.button() == Qt.MouseButton.LeftButton:
            # Check if click is near window edges (for resizing)
            margin = 8  # Resize margin
            title_bar_height = 28  # Title bar height - exclude from resize
            rect = self.rect()
            pos = event.pos()
            
            # Don't allow resize on title bar (it's for dragging only)
            if pos.y() <= title_bar_height:
                super().mousePressEvent(event)
                return
            
            # Check corners first (for diagonal resize) - check bottom corners first since they're more common
            if pos.x() <= margin and pos.y() >= rect.height() - margin:
                _info_popup_begin_resize(self, 'bottom-left', event.globalPosition().toPoint())
                event.accept()
                return
            elif pos.x() >= rect.width() - margin and pos.y() >= rect.height() - margin:
                _info_popup_begin_resize(self, 'bottom-right', event.globalPosition().toPoint())
                event.accept()
                return
            elif pos.x() <= margin and pos.y() <= title_bar_height + margin:
                _info_popup_begin_resize(self, 'top-left', event.globalPosition().toPoint())
                event.accept()
                return
            elif pos.x() >= rect.width() - margin and pos.y() <= title_bar_height + margin:
                _info_popup_begin_resize(self, 'top-right', event.globalPosition().toPoint())
                event.accept()
                return
            # Check edges (only if not in a corner)
            elif pos.x() <= margin:
                _info_popup_begin_resize(self, 'left', event.globalPosition().toPoint())
                event.accept()
                return
            elif pos.x() >= rect.width() - margin:
                _info_popup_begin_resize(self, 'right', event.globalPosition().toPoint())
                event.accept()
                return
            elif pos.y() >= rect.height() - margin:
                _info_popup_begin_resize(self, 'bottom', event.globalPosition().toPoint())
                event.accept()
                return
        
        super().mousePressEvent(event)
    
    def mouseMoveEvent(self, event):
        """Handle mouse move for resizing"""
        if self._resizing and event.buttons() & Qt.MouseButton.LeftButton:
            _info_popup_apply_resize_from_global(self, event.globalPosition().toPoint())
            event.accept()
            return
        else:
            # Update cursor based on position for resize indication
            margin = 8
            rect = self.rect()
            pos = event.pos()
            
            if (pos.x() <= margin and pos.y() <= margin) or (pos.x() >= rect.width() - margin and pos.y() >= rect.height() - margin):
                # Diagonal resize cursors
                if pos.x() <= margin and pos.y() <= margin:
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)  # Top-left
                else:
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)  # Bottom-right
            elif (pos.x() >= rect.width() - margin and pos.y() <= margin) or (pos.x() <= margin and pos.y() >= rect.height() - margin):
                # Other diagonal resize cursors
                if pos.x() >= rect.width() - margin and pos.y() <= margin:
                    self.setCursor(Qt.CursorShape.SizeBDiagCursor)  # Top-right
                else:
                    self.setCursor(Qt.CursorShape.SizeFDiagCursor)  # Bottom-left
            elif pos.x() <= margin or pos.x() >= rect.width() - margin:
                self.setCursor(Qt.CursorShape.SizeHorCursor)  # Horizontal resize
            elif pos.y() <= margin or pos.y() >= rect.height() - margin:
                self.setCursor(Qt.CursorShape.SizeVerCursor)  # Vertical resize
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
        
        super().mouseMoveEvent(event)
    
    def mouseReleaseEvent(self, event):
        """Handle mouse release for tab-drag and resizing"""
        if event.button() == Qt.MouseButton.LeftButton:
            if getattr(self, '_dragging', False):
                self._dragging = False
                self._tab_drag_press_global = None
                if self.mouseGrabber() == self:
                    self.releaseMouse()
                event.accept()
                return
            _info_popup_end_resize(self)
            event.accept()
            return
        
        super().mouseReleaseEvent(event)
    
    def hide_popup(self):
        """Hide the popup"""
        if self._hide_timer:
            self._hide_timer.stop()
        kb_ret = getattr(self, "_keyboard_refocus_widget", None)
        self._keyboard_refocus_widget = None
        ret = getattr(self, "_focus_return_widget", None)
        self._focus_return_widget = None
        self.hide()

        def _restore_focus():
            if kb_ret is not None:
                try:
                    from modules.keyboard_focus import force_keyboard_focus_ring

                    if not kb_ret.isVisible() or not kb_ret.isEnabled():
                        return
                    win = kb_ret.window()
                    if win is not None and win.isVisible():
                        win.raise_()
                        win.activateWindow()
                    kb_ret.setFocus(Qt.FocusReason.TabFocusReason)
                    force_keyboard_focus_ring(kb_ret)
                except RuntimeError:
                    pass
                return
            if ret is None:
                return
            try:
                if not ret.isVisible() or not ret.isEnabled():
                    return
                win = ret.window()
                if win is not None and win.isVisible():
                    win.raise_()
                    win.activateWindow()
                ret.setFocus(Qt.FocusReason.PopupFocusReason)
            except RuntimeError:
                pass

        QTimer.singleShot(0, _restore_focus)


# ============================================================================
# ARTIST IMAGE LIGHTBOX (full-screen overlay for high-res artist photo)
# ============================================================================

def _image_viewer_dialog_for_modal_lightbox(widget):
    """Return the visible image-viewer QDialog when `widget` belongs to that UI (for window-modal lightbox).

    ApplicationModal + parent=None over a Tool QDialog while PlayerWindow is hidden is a fragile mix on
    Windows (focus and input can land on IV chrome or the main window after the overlay closes).
    """
    if widget is None:
        return None
    cur = widget
    for _ in range(48):
        if cur is None:
            break
        for win in (getattr(cur, "_main_window", None), cur):
            if win is None or not hasattr(win, "_image_viewer_dialog"):
                continue
            iv = getattr(win, "_image_viewer_dialog", None)
            if iv is None:
                continue
            try:
                if iv.isVisible():
                    return iv
            except RuntimeError:
                pass
        try:
            cur = cur.parentWidget()
        except RuntimeError:
            break
    return None


class ArtistImageLightbox(QWidget):
    """Full-screen lightbox: dark overlay, image scaled to fit (e.g. 90% of screen). Click, Esc, Enter, or Space to close."""

    # At most one album/artist image lightbox; used to block global player shortcuts (Space, etc.).
    _active_instance = None

    def __init__(self, pixmap, parent=None, on_close=None, content_kind=None):
        super().__init__(parent)
        self._on_close = on_close  # Optional callback when lightbox is closed (e.g. refocus the popup)
        self._content_kind = content_kind  # "album_cover" | "artist" | None — HQ async refresh targets this instance
        self._modal_keys_armed = False
        # Defer actual close() so the current mouse/key sequence can finish; synchronous close on mousePress
        # under an ApplicationModal overlay can leave a ButtonRelease (or synthetic click) on Windows to hit
        # widgets that appear underneath (e.g. image viewer ✕ → dialog.close()).
        self._deferred_close_timer = QTimer(self)
        self._deferred_close_timer.setSingleShot(True)
        self._deferred_close_timer.timeout.connect(self._finish_deferred_close)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Top hint: stack above in-app Tool popups and other StaysOnTop windows (nano, pinned main).
        # Omit Tool — on Windows it can sit below sibling topmost windows that also use StaysOnTop.
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        # When parent is the image viewer QDialog, use WindowModal so teardown stays in that window's
        # modality chain (ApplicationModal + hidden main + Tool IV mis-routes focus/clicks on Windows).
        if parent is not None:
            try:
                self.setWindowModality(
                    Qt.WindowModality.WindowModal
                    if parent.isWindow()
                    else Qt.WindowModality.ApplicationModal
                )
            except Exception:
                self.setWindowModality(Qt.WindowModality.ApplicationModal)
        else:
            self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setStyleSheet("background-color: rgba(0, 0, 0, 0.92);")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label = QLabel(self)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setStyleSheet("background: transparent; border: none;")
        self._label.setScaledContents(False)
        # Let clicks on the image pass through to this widget so clicking the image closes the lightbox (and refocus runs)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._label)
        self._pixmap = pixmap
        self._update_pixmap()
        self._close_shortcuts = []
        for key in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(self._close_from_shortcut)
            self._close_shortcuts.append(sc)

    def _update_pixmap(self):
        try:
            from modules.qt_compat import is_qobject_deleted

            if is_qobject_deleted(self):
                return
        except Exception:
            return
        if not self._pixmap or self._pixmap.isNull() or self.width() <= 0 or self.height() <= 0:
            return
        pad = 48
        w = max(100, self.width() - pad)
        h = max(100, self.height() - pad)
        scaled = self._pixmap.scaled(
            w, h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._label.setPixmap(scaled)

    def set_source_pixmap(self, pixmap):
        """Replace the full-resolution source (e.g. after async HQ download) and refresh the scaled display."""
        try:
            from modules.qt_compat import is_qobject_deleted

            if is_qobject_deleted(self):
                return
        except Exception:
            return
        self._pixmap = pixmap
        try:
            if self.isVisible():
                self._update_pixmap()
        except RuntimeError:
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._update_pixmap()
        self._arm_modal_keys()
        # Take keyboard focus after the window is fully shown so Enter/Space/Esc target this lightbox.
        QTimer.singleShot(0, self._take_input_focus)
        # Re-stack after other code raises popups / mode windows (always-on-top race).
        QTimer.singleShot(100, self._stack_above_app_windows)
        QTimer.singleShot(0, self._iv_sync_transient_parent)

    def _iv_sync_transient_parent(self):
        """Tie the lightbox to the image viewer as a transient window so the OS modal stack matches Qt."""
        try:
            p = self.parentWidget()
            if p is None or not p.isWindow():
                return
            ph = p.windowHandle()
            lh = self.windowHandle()
            if ph is not None and lh is not None:
                lh.setTransientParent(ph)
        except Exception:
            pass

    def hideEvent(self, event):
        t = getattr(self, "_deferred_close_timer", None)
        if t is not None and t.isActive():
            t.stop()
        self._disarm_modal_keys()
        super().hideEvent(event)

    def _arm_modal_keys(self):
        """Grab keys app-wide so main-window ApplicationShortcut (e.g. Space) does not fire under this overlay."""
        if self._modal_keys_armed:
            return
        app = QApplication.instance()
        if app:
            app.installEventFilter(self)
        try:
            self.grabKeyboard()
        except Exception:
            pass
        ArtistImageLightbox._active_instance = self
        self._modal_keys_armed = True

    def _disarm_modal_keys(self):
        if not self._modal_keys_armed:
            return
        self._modal_keys_armed = False
        app = QApplication.instance()
        if app:
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        if ArtistImageLightbox._active_instance is self:
            ArtistImageLightbox._active_instance = None

    def eventFilter(self, obj, event):
        if not self._modal_keys_armed:
            return False
        try:
            if not self.isVisible():
                return False
        except RuntimeError:
            return False
        et = event.type()
        if et not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride):
            return False
        if not isinstance(event, QKeyEvent):
            return False
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False
        if event.key() not in (
            Qt.Key.Key_Escape,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Space,
        ):
            return False
        try:
            event.accept()
        except Exception:
            pass
        self._request_close(15)
        return True

    def _stack_above_app_windows(self):
        """Raise above other topmost in-app windows; on Windows use HWND_TOPMOST so we win vs. pin + Tool popups."""
        if not self.isVisible():
            return
        try:
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        except Exception:
            pass
        self.raise_()
        self.activateWindow()
        if sys.platform != "win32":
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            if not hwnd:
                return
            HWND_TOPMOST = -1
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_SHOWWINDOW = 0x0040
            ctypes.windll.user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
            )
        except Exception:
            pass

    def _take_input_focus(self):
        if not self.isVisible():
            return
        self._stack_above_app_windows()
        self.setFocus(Qt.FocusReason.PopupFocusReason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_pixmap()

    def _finish_deferred_close(self):
        try:
            from modules.qt_compat import is_qobject_deleted

            if is_qobject_deleted(self):
                return
        except Exception:
            return
        try:
            if self.isVisible():
                self.close()
        except RuntimeError:
            pass

    def _request_close(self, delay_ms: int):
        """Schedule close after delay_ms so paired mouse release / focus churn cannot hit widgets below."""
        t = getattr(self, "_deferred_close_timer", None)
        if t is None or t.isActive():
            return
        t.start(max(0, int(delay_ms)))

    def mousePressEvent(self, event):
        # Longer delay than keyboard: dismiss is usually click; release must not reach IV chrome (Windows).
        self._request_close(50)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._request_close(15)
            event.accept()
        else:
            super().keyPressEvent(event)

    def _close_from_shortcut(self):
        if self.isVisible():
            self._request_close(15)

    def closeEvent(self, event):
        t = getattr(self, "_deferred_close_timer", None)
        if t is not None and t.isActive():
            t.stop()
        self._disarm_modal_keys()
        if getattr(self, "_on_close", None):
            try:
                self._on_close()
            except Exception:
                pass
        super().closeEvent(event)


def is_album_artist_image_lightbox_open():
    """True while the album/artist full-screen image lightbox is visible (blocks global player shortcuts)."""
    inst = ArtistImageLightbox._active_instance
    if inst is None:
        return False
    try:
        return bool(inst.isVisible())
    except RuntimeError:
        return False


# ============================================================================
# ARTIST INFO POPUP (Fan account menu – artist bio from #bio-container)
# ============================================================================

class ArtistInfoPopup(QWidget):
    """Popup showing artist bio: image, name, location, bio text, band links. Draggable, content fade-in, theme-aware (no resizing)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._dragging = False
        self._drag_start_pos = QPoint()
        self._hide_timer = None
        self._is_fading = False

        self._container = QFrame(self)
        self._container.setObjectName("artistInfoContainer")
        self._title_bar = QFrame(self._container)
        self._title_bar.setObjectName("artistInfoTitleBar")
        self._title_bar.setFixedHeight(28)
        title_layout = QHBoxLayout(self._title_bar)
        title_layout.setContentsMargins(8, 4, 4, 4)
        self.title_label = QLabel("Artist Info", self._title_bar)
        title_layout.addWidget(self.title_label)
        title_layout.addStretch(1)
        self._close_btn = QPushButton(self._title_bar)
        self._close_btn.setFixedSize(20, 20)
        self._close_btn.setToolTip("Close")
        if HAS_QT_AWESOME:
            icon = get_icon("close", color="#e0e0e0")
            if icon:
                self._close_btn.setIcon(icon)
                self._close_btn.setIconSize(QSize(14, 14))
        if self._close_btn.icon().isNull():
            self._close_btn.setText("×")
        self._close_btn.clicked.connect(self.hide_popup)
        self._close_btn.installEventFilter(self)
        title_layout.addWidget(self._close_btn)
        # Draggable title bar (same as TrackInfoPopup)
        self._title_bar.mousePressEvent = self._artist_title_bar_mouse_press
        self._title_bar.mouseMoveEvent = self._artist_title_bar_mouse_move
        self._title_bar.mouseReleaseEvent = self._artist_title_bar_mouse_release

        content = QWidget(self._container)
        self._content_widget = content
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setSpacing(6)
        self._image_label = QLabel(content)
        self._image_label.setFixedSize(120, 120)
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setStyleSheet("background-color: transparent; border: none;")
        self._image_label.setScaledContents(False)
        # Custom themed "tooltip" (Qt's native tooltip ignores stylesheet for widgets in a Tool window on some platforms)
        self._image_tooltip_frame = QFrame(self._image_label)
        self._image_tooltip_frame.setObjectName("artistInfoImageTooltip")
        self._image_tooltip_frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._image_tooltip_frame.setGeometry(0, 92, 120, 28)
        self._image_tooltip_frame.hide()
        tt_layout = QHBoxLayout(self._image_tooltip_frame)
        tt_layout.setContentsMargins(6, 4, 6, 4)
        tt_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_tooltip_label = QLabel("Click to view full size", self._image_tooltip_frame)
        self._image_tooltip_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        tt_layout.addWidget(self._image_tooltip_label)
        content_layout.addWidget(self._image_label, 0, Qt.AlignmentFlag.AlignCenter)
        self._name_label = QLabel(content)
        self._name_label.setWordWrap(True)
        content_layout.addWidget(self._name_label)
        self._location_label = QLabel(content)
        self._location_label.setWordWrap(True)
        content_layout.addWidget(self._location_label)
        self._bio_label = LinkableTextEdit(content)
        self._bio_label.setReadOnly(True)
        self._bio_label.setFrameShape(QFrame.Shape.NoFrame)
        self._bio_label.setFrameShadow(QFrame.Shadow.Plain)
        self._bio_label.setMinimumHeight(40)
        self._bio_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._bio_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        content_layout.addWidget(self._bio_label)
        self._links_widget = QWidget(content)
        self._links_layout = QVBoxLayout(self._links_widget)
        self._links_layout.setContentsMargins(0, 4, 0, 0)
        content_layout.addWidget(self._links_widget)

        self._content_opacity_effect = QGraphicsOpacityEffect(content)
        self._content_opacity_effect.setOpacity(0.0)
        content.setGraphicsEffect(self._content_opacity_effect)

        self._scroll_area = QScrollArea(self._container)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll_area.setFrameShadow(QFrame.Shadow.Plain)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll_area.setWidget(content)

        main_layout = QVBoxLayout(self._container)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(self._title_bar)
        main_layout.addWidget(self._scroll_area)
        # Loading overlay (stacked on top of scroll area when refreshing on URL change)
        self._loading_overlay = QFrame(self._container)
        self._loading_overlay.setObjectName("artistInfoLoadingOverlay")
        self._loading_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        overlay_layout = QVBoxLayout(self._loading_overlay)
        overlay_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_label = QLabel("Updating…", self._loading_overlay)
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        overlay_layout.addWidget(self._loading_label)
        self._loading_overlay.hide()
        self._artist_image_pixmap = None
        self._image_label.installEventFilter(self)

        main = QVBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.addWidget(self._container)

        self.setMinimumSize(200, 415)
        self.setMaximumSize(16777215, 16777215)
        self._apply_theme()
        install_info_popup_copy_shortcut(self)

    def _apply_theme(self):
        p = _get_palette_for_delegate(self) or _get_palette_from_widget(self)
        if not p:
            p = {}
        bg_main = p.get("bg_main", "#2b2b2b")
        bg_hover = p.get("bg_hover", "#3a3a3a")
        bg_pressed = p.get("bg_pressed", "#4a4a4a")
        text_primary = p.get("text_primary", "#e0e0e0")
        text_secondary = p.get("text_secondary", "#999")
        icon_color = p.get("icon_default", text_primary)
        border = _themed_panel_outline(bg_main)
        accent = p.get("accent", "#4a90e2")
        # Same tooltip style as main window (bg_main, contrasting text, accent border) so "Close" and "Click to view full size" both look the same and are readable
        tt_bg = p.get("bg_main", "#2b2b2b")
        tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
        tooltip_ss = (
            f"QToolTip, QTipLabel {{ background-color: {tt_bg}; color: {tt_text}; "
            f"border: 1px solid {accent}; padding: 4px 6px; font-size: 11px; }}"
        )
        self._container.setStyleSheet(
            f"QFrame#artistInfoContainer {{ background-color: {bg_main}; border: 1px solid {border}; border-radius: 6px; }} {tooltip_ss}"
        )
        self._title_bar.setStyleSheet(f"QFrame#artistInfoTitleBar {{ background-color: {bg_main}; border: none; border-top-left-radius: 6px; border-top-right-radius: 6px; }}")
        self.title_label.setStyleSheet(f"QLabel {{ color: {text_primary}; font-size: 12px; font-weight: bold; background-color: transparent; border: none; }}")
        # Close button: fixed red hover with white icon/text regardless of theme
        self._close_btn.setStyleSheet(
            f"QPushButton {{ background-color: transparent; border: none; color: {text_primary}; }} "
            f"QPushButton:hover {{ background-color: #ff4444; border-radius: 3px; color: #ffffff; }} "
            f"QPushButton:pressed {{ background-color: #e63b3b; color: #ffffff; }}"
        )
        self._image_label.setStyleSheet("background-color: transparent; border: none;")
        if getattr(self, "_image_tooltip_frame", None):
            self._image_tooltip_frame.setStyleSheet(
                f"QFrame#artistInfoImageTooltip {{ background-color: {tt_bg}; color: {tt_text}; "
                f"border: 1px solid {accent}; border-radius: 3px; }}"
            )
            if getattr(self, "_image_tooltip_label", None):
                self._image_tooltip_label.setStyleSheet(f"color: {tt_text}; font-size: 11px; background: transparent; border: none;")
        self._artist_close_icon_color = icon_color
        if HAS_QT_AWESOME:
            icon = get_icon("close", color=icon_color)
            if icon:
                self._close_btn.setIcon(icon)
        if getattr(self, "_scroll_area", None) and self._scroll_area.viewport():
            self._scroll_area.viewport().setStyleSheet(f"background-color: {bg_main}; border: none; {tooltip_ss}")
        if getattr(self, "_content_widget", None):
            self._content_widget.setStyleSheet(f"background-color: {bg_main}; {tooltip_ss}")
        self._name_label.setStyleSheet(f"QLabel {{ color: {text_primary}; font-size: 13px; font-weight: bold; background-color: transparent; border: none; }}")
        self._location_label.setStyleSheet(f"QLabel {{ color: {text_primary}; font-size: 11px; background-color: transparent; border: none; }}")
        scroll_handle = accent
        scroll_handle_hover = p.get("accent_hover", accent)
        self._bio_label.setStyleSheet(f"QTextEdit {{ color: {text_primary}; font-size: 11px; background-color: transparent; border: none; }} "
            f"QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }} "
            f"QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }} "
            f"QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }} "
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }} "
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}")
        scroll_bar_style = (
            f"QScrollArea {{ background-color: {bg_main}; border: none; }} "
            f"QScrollArea > QWidget#qt_scrollarea_viewport {{ background-color: {bg_main}; border: none; }} "
            f"QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }} "
            f"QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }} "
            f"QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }} "
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }} "
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
        )
        self._scroll_area.setStyleSheet(scroll_bar_style)
        if getattr(self, "_loading_overlay", None):
            self._loading_overlay.setStyleSheet(
                f"QFrame#artistInfoLoadingOverlay {{ background-color: rgba(0,0,0,0.6); border: none; }} "
                f"QLabel {{ color: {text_primary}; font-size: 12px; background: transparent; border: none; }}"
            )
            self._loading_label.setStyleSheet(f"color: {text_primary}; font-size: 12px; background: transparent; border: none;")
    def show_loading(self):
        """Show loading overlay (e.g. while refreshing artist info on URL change)."""
        if not getattr(self, "_loading_overlay", None):
            return
        self._loading_overlay.setGeometry(self._scroll_area.geometry())
        self._loading_overlay.raise_()
        self._loading_overlay.show()

    def hide_loading(self):
        """Hide loading overlay."""
        if getattr(self, "_loading_overlay", None):
            self._loading_overlay.hide()

    def _refocus_after_lightbox(self):
        """Refocus this popup after the artist image lightbox closes."""
        if self.isVisible():
            self.raise_()
            had_show_without = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            if had_show_without:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            self.activateWindow()
            if had_show_without:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _show_image_overlay(self):
        """Show artist image in a full-screen lightbox (scaled to fit screen). Click or Escape to close."""
        if not getattr(self, "_artist_image_pixmap", None) or self._artist_image_pixmap.isNull():
            return
        screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) if self.window() else None
        if not screen:
            screen = QApplication.primaryScreen()
        geom = screen.availableGeometry() if screen else QRect(0, 0, 800, 600)
        on_close = lambda: QTimer.singleShot(0, self._refocus_after_lightbox)
        lb_parent = _image_viewer_dialog_for_modal_lightbox(self)
        lightbox = ArtistImageLightbox(self._artist_image_pixmap, parent=lb_parent, on_close=on_close, content_kind="artist")
        lightbox.setGeometry(geom)
        lightbox.show()
        lightbox.raise_()
        lightbox.activateWindow()
        lightbox.setFocus(Qt.FocusReason.PopupFocusReason)

    def eventFilter(self, obj, event):
        # Close button: force white icon on red hover background regardless of theme
        if obj is getattr(self, "_close_btn", None) and HAS_QT_AWESOME:
            if event.type() == QEvent.Type.Enter:
                try:
                    icon = get_icon("close", color="#ffffff")
                    if icon:
                        self._close_btn.setIcon(icon)
                        self._close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            elif event.type() == QEvent.Type.Leave:
                try:
                    icon_color = getattr(self, "_artist_close_icon_color", "#e0e0e0")
                    icon = get_icon("close", color=icon_color)
                    if icon:
                        self._close_btn.setIcon(icon)
                        self._close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            return False

        if obj == self._image_label:
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if getattr(self, "_artist_image_pixmap", None) and not self._artist_image_pixmap.isNull():
                    self._show_image_overlay()
                    return True
            elif event.type() == QEvent.Type.Enter:
                if getattr(self, "_artist_image_pixmap", None) and getattr(self, "_image_tooltip_frame", None):
                    self._image_tooltip_frame.show()
                    self._image_tooltip_frame.raise_()
            elif event.type() == QEvent.Type.Leave:
                if getattr(self, "_image_tooltip_frame", None):
                    self._image_tooltip_frame.hide()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_loading_overlay", None) and self._loading_overlay.isVisible():
            self._loading_overlay.setGeometry(self._scroll_area.geometry())

    def show_artist_info(self, bio_dict, image_path, global_pos):
        """Show popup with artist bio. bio_dict: bandName, location, bioText, links. image_path: local path or None. Same initial size and behavior as TrackInfoPopup."""
        if not bio_dict:
            return
        import html as html_module
        self._apply_theme()
        self.title_label.setText("Artist Info")
        self._image_label.setPixmap(QPixmap())
        self._artist_image_pixmap = None
        self._image_label.setVisible(bool(image_path))
        if getattr(self, "_image_tooltip_frame", None):
            self._image_tooltip_frame.hide()
        if image_path:
            try:
                pm = QPixmap(image_path)
                if not pm.isNull():
                    self._artist_image_pixmap = pm
                    self._image_label.setPixmap(pm.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                    self._image_label.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
            except Exception:
                self._image_label.setVisible(False)
                self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
        self._image_label.setToolTip("")  # Use custom themed hover label instead of native tooltip
        name = (bio_dict.get("bandName") or "").strip()
        location = (bio_dict.get("location") or "").strip()
        bio_text = (bio_dict.get("bioText") or "").strip()
        links = bio_dict.get("links") or []
        p = _get_palette_for_delegate(self) or _get_palette_from_widget(self) or {}
        text_primary = p.get("text_primary", "#e0e0e0")
        link_color = p.get("accent", "#4a90e2")

        self._name_label.setText(html_module.unescape(name) if name else "")
        self._name_label.setVisible(bool(name))
        self._location_label.setText(html_module.unescape(location) if location else "")
        self._location_label.setVisible(bool(location))

        def escape_html(s):
            return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        html_parts = []
        if bio_text:
            bio_text = _normalize_artist_bio_text(bio_text)
            if bio_text:
                bio_text = escape_html(bio_text).replace("\n", "<br/>")
                html_parts.append(f'<div style="color: {text_primary}; margin: 0;">{bio_text}</div>')
        if html_parts and links:
            html_parts.append("<br/>")
        for link in links:
            href = (link.get("href") or "").strip()
            text = (link.get("text") or "").strip() or href
            if not href:
                continue
            if not href.startswith("http://") and not href.startswith("https://"):
                href = "https://" + href
            link_text = escape_html(html_module.unescape(text))
            html_parts.append(f'<a href="{href}" style="color: {link_color}; text-decoration: underline;">{link_text}</a><br/>')
        if html_parts:
            self._bio_label.setHtml(f'<div style="color: {text_primary}; line-height: 1.4;">{"".join(html_parts)}</div>')
            self._bio_label.setVisible(True)
        else:
            self._bio_label.setVisible(False)
        while self._links_layout.count():
            item = self._links_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._links_widget.setVisible(False)

        self._is_fading = False
        if self._content_opacity_effect:
            self._content_opacity_effect.setOpacity(0.0)

        screen = QApplication.screenAt(global_pos) if hasattr(QApplication, "screenAt") else None
        if not screen:
            screen = QApplication.primaryScreen()
        screen_geom = screen.availableGeometry() if screen else QRect(0, 0, 400, 400)
        fixed_width = min(250, screen_geom.width() - 100)
        title_bar_height_px = 28
        initial_max_content_height = 250
        content_padding = 16
        x = global_pos.x() + 12
        y = global_pos.y() + 12
        if x + fixed_width > screen_geom.right():
            x = global_pos.x() - fixed_width - 12
        self.setFixedWidth(fixed_width)
        self.resize(fixed_width, title_bar_height_px + initial_max_content_height + content_padding)
        self.move(x, y)
        self.show()
        self.raise_()
        QApplication.processEvents()

        def measure_and_set_height():
            content_w = self._content_widget
            content_w.updateGeometry()
            QApplication.processEvents()
            hint_h = content_w.sizeHint().height()
            if hint_h <= 0:
                content_w.adjustSize()
                hint_h = content_w.height()
            content_height = max(30, min(hint_h, initial_max_content_height))
            total_popup_height = max(415, title_bar_height_px + content_height + content_padding)
            if y + total_popup_height > screen_geom.bottom():
                new_y = screen_geom.bottom() - total_popup_height - 12
                self.move(self.x(), new_y)
            self.setFixedHeight(total_popup_height)
            self.setFixedWidth(fixed_width)
            self.resize(self.width(), total_popup_height)
            QApplication.processEvents()

            def fade_in_content():
                if self._is_fading or not self._content_opacity_effect:
                    return
                self._is_fading = True
                fade_steps = 10
                fade_duration = 200
                step_delay = fade_duration // fade_steps
                current_step = [0]

                def fade_step():
                    if not self._is_fading or not self._content_opacity_effect:
                        self._is_fading = False
                        return
                    current_step[0] += 1
                    opacity = min(1.0, current_step[0] / fade_steps)
                    self._content_opacity_effect.setOpacity(opacity)
                    if current_step[0] < fade_steps:
                        QTimer.singleShot(step_delay, fade_step)
                    else:
                        self._is_fading = False
                fade_step()
            QTimer.singleShot(100, fade_in_content)
        QTimer.singleShot(20, measure_and_set_height)

    def update_content(self, bio_dict, image_path):
        """Update popup content and theme in place (e.g. when player URL changes). Does not move, resize, or re-show the popup."""
        if not bio_dict:
            return
        import html as html_module
        self._apply_theme()
        self.title_label.setText("Artist Info")
        self._image_label.setPixmap(QPixmap())
        self._artist_image_pixmap = None
        self._image_label.setVisible(bool(image_path))
        if getattr(self, "_image_tooltip_frame", None):
            self._image_tooltip_frame.hide()
        if image_path:
            try:
                pm = QPixmap(image_path)
                if not pm.isNull():
                    self._artist_image_pixmap = pm
                    self._image_label.setPixmap(pm.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                    self._image_label.setCursor(Qt.CursorShape.PointingHandCursor)
                else:
                    self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
            except Exception:
                self._image_label.setVisible(False)
                self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self._image_label.setCursor(Qt.CursorShape.ArrowCursor)
        self._image_label.setToolTip("")  # Use custom themed hover label instead of native tooltip
        name = (bio_dict.get("bandName") or "").strip()
        location = (bio_dict.get("location") or "").strip()
        bio_text = (bio_dict.get("bioText") or "").strip()
        links = bio_dict.get("links") or []
        p = _get_palette_for_delegate(self) or _get_palette_from_widget(self) or {}
        text_primary = p.get("text_primary", "#e0e0e0")
        link_color = p.get("accent", "#4a90e2")
        self._name_label.setText(html_module.unescape(name) if name else "")
        self._name_label.setVisible(bool(name))
        self._location_label.setText(html_module.unescape(location) if location else "")
        self._location_label.setVisible(bool(location))

        def escape_html(s):
            return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html_parts = []
        if bio_text:
            bio_text = _normalize_artist_bio_text(bio_text)
            if bio_text:
                bio_text = escape_html(bio_text).replace("\n", "<br/>")
                html_parts.append(f'<div style="color: {text_primary}; margin: 0;">{bio_text}</div>')
        if html_parts and links:
            html_parts.append("<br/>")
        for link in links:
            href = (link.get("href") or "").strip()
            text = (link.get("text") or "").strip() or href
            if not href:
                continue
            if not href.startswith("http://") and not href.startswith("https://"):
                href = "https://" + href
            link_text = escape_html(html_module.unescape(text))
            html_parts.append(f'<a href="{href}" style="color: {link_color}; text-decoration: underline;">{link_text}</a><br/>')
        if html_parts:
            self._bio_label.setHtml(f'<div style="color: {text_primary}; line-height: 1.4;">{"".join(html_parts)}</div>')
            self._bio_label.setVisible(True)
        else:
            self._bio_label.setVisible(False)
        while self._links_layout.count():
            item = self._links_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._links_widget.setVisible(False)
        self.hide_loading()

    def _artist_title_bar_mouse_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def _artist_title_bar_mouse_move(self, event):
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_start_pos)
            event.accept()

    def _artist_title_bar_mouse_release(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()

    def hide_popup(self):
        if self._hide_timer:
            self._hide_timer.stop()
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme()


# ============================================================================
# COMBINED ALBUM / ARTIST / SUPPORT POPUP (default 250x416 minimum, resizable, 3 tabs)
# ============================================================================

_ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH = 250
_ALBUM_ARTIST_SUPPORT_DEFAULT_HEIGHT = 416
_ALBUM_ARTIST_SUPPORT_MIN_HEIGHT = _ALBUM_ARTIST_SUPPORT_DEFAULT_HEIGHT // 2
_ALBUM_ARTIST_TAB_ART_PX = 120


def _album_artist_tab_art_band(parent, image_label: QLabel) -> QWidget:
    """Center art within the default popup width; wider popups add space to the right only."""
    band = QWidget(parent)
    band.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    band_lyt = QHBoxLayout(band)
    band_lyt.setContentsMargins(0, 0, 0, 0)
    band_lyt.setSpacing(0)
    column = QWidget(band)
    column.setFixedWidth(_ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH)
    column.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    column_lyt = QHBoxLayout(column)
    column_lyt.setContentsMargins(0, 0, 0, 0)
    column_lyt.addStretch(1)
    column_lyt.addWidget(image_label, 0, Qt.AlignmentFlag.AlignTop)
    column_lyt.addStretch(1)
    band_lyt.addWidget(column, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    band_lyt.addStretch(1)
    return band


class AlbumArtistSupportPopup(QWidget):
    """Single popup with tabs: Album, Artist, Support. Default 250x416; min height 208; user may resize larger. All 3 tabs populated from either entry point."""

    TAB_ALBUM = 0
    TAB_ARTIST = 1
    TAB_SUPPORT = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._dragging = False
        self._drag_start_pos = QPoint()
        self._resizing = False
        self._resize_start_pos = QPoint()
        self._resize_start_geometry = QRect()
        self._resize_edge = None
        self._tab_drag_press_global = None
        self._tab_drag_threshold = 5
        self._link_map = {}
        self._supported_by_html_last = None
        self._album_html_last = None
        self._current_text = None
        self._main_window = parent  # Use for artist fetch so we always hit the window that has get_artist_bio_from_fan_runner
        self._artist_image_cache_key = None  # MD5 of bioImageUrl; matches artist_bio disk cache + optional *_hq.jpg
        self._artist_image_lightbox_pixmap = None  # Lightbox source (may upgrade to HQ file when setting on)
        self._popup_url_loading = False  # True while URL is loading / popup content is updating; blocks tab switching
        self._album_artist_active_lightbox = None  # ArtistImageLightbox while open; Esc closes it before the popup
        self._album_artist_esc_shortcut_obj = None  # QShortcut ref — disabled while lightbox is open so Esc targets lightbox
        self._album_artist_lightbox_closed_at = 0.0  # Prevent key-repeat reopen flash immediately after close

        # When another app has focus, we don't get enterEvent; poll cursor and activate if over popup so hover states work.
        # Single recurring timer, only active while popup is visible (start/stop in showEvent/hideEvent). See STARTUP_AND_TIMERS.md.
        self._hover_activate_timer = QTimer(self)
        self._hover_activate_timer.setInterval(200)
        self._hover_activate_timer.timeout.connect(self._check_hover_activate)

        self._container = QFrame(self)
        self._container.setObjectName("albumArtistSupportContainer")

        title_bar = QFrame(self._container)
        title_bar.setObjectName("albumArtistSupportTitleBar")
        title_bar.setFixedHeight(28)
        title_bar.mousePressEvent = self._title_bar_press
        title_bar.mouseMoveEvent = self._title_bar_move
        title_bar.mouseReleaseEvent = self._title_bar_release
        self._title_bar = title_bar
        tb_layout = QHBoxLayout(title_bar)
        tb_layout.setContentsMargins(6, 2, 2, 2)
        tb_layout.setSpacing(8)

        self._tab_album_btn = QPushButton("Album", title_bar)
        self._tab_album_btn.setObjectName("albumArtistSupportTabAlbum")
        self._tab_album_btn.setCheckable(True)
        self._tab_album_btn.setChecked(True)
        self._tab_album_btn.setFixedHeight(22)
        self._tab_album_btn.setFixedWidth(60)
        self._tab_album_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._tab_artist_btn = QPushButton("Artist", title_bar)
        self._tab_artist_btn.setObjectName("albumArtistSupportTabArtist")
        self._tab_artist_btn.setCheckable(True)
        self._tab_artist_btn.setFixedHeight(22)
        self._tab_artist_btn.setFixedWidth(52)
        self._tab_artist_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._tab_support_btn = QPushButton("Support", title_bar)
        self._tab_support_btn.setObjectName("albumArtistSupportTabSupport")
        self._tab_support_btn.setCheckable(True)
        self._tab_support_btn.setFixedHeight(22)
        # Wider than Album/Artist: "Support" + 2px focus ring needs more room than 1px hover border (avoids clipping the S).
        self._tab_support_btn.setFixedWidth(70)
        self._tab_support_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._tab_support_btn.setVisible(False)

        tb_layout.addWidget(self._tab_album_btn)
        tb_layout.addWidget(self._tab_artist_btn)
        tb_layout.addWidget(self._tab_support_btn)
        tb_layout.addStretch()

        close_btn = QPushButton(title_bar)
        close_btn.setFixedSize(20, 20)
        close_btn.setToolTip("Close")
        if HAS_QT_AWESOME:
            try:
                icon = get_icon("close", color="#e0e0e0")
                if icon:
                    close_btn.setIcon(icon)
                    close_btn.setIconSize(QSize(14, 14))
            except Exception:
                pass
        if close_btn.icon().isNull():
            close_btn.setText("×")
        close_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        close_btn.clicked.connect(self.hide_popup)
        close_btn.installEventFilter(self)  # red hover + white icon regardless of theme
        tb_layout.addWidget(close_btn)

        self._track_info_close_btn = close_btn  # for theme

        self._stack = QStackedWidget(self._container)
        self._stack.setFrameShape(QFrame.Shape.NoFrame)
        self._stack.setFrameShadow(QFrame.Shadow.Plain)
        content_layout = QVBoxLayout(self._container)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addWidget(title_bar)
        content_layout.addWidget(self._stack, 1)

        # Page 0: Album (cover + text in one scrollable page; match Artist tab tight spacing)
        self._album_page = QWidget()
        album_page = self._album_page
        album_lyt = QVBoxLayout(album_page)
        album_lyt.setContentsMargins(0, 4, 0, 8)  # Horizontal inset only on text block (art uses full default width)
        album_lyt.setSpacing(6)  # Match Artist tab (was 8)
        album_lyt.setAlignment(Qt.AlignmentFlag.AlignTop)
        # Album cover (reuses already-downloaded cover art from main window cache; click for lightbox)
        self._album_cover_label = QLabel(album_page)
        # Match Artist tab image size for visual consistency
        self._album_cover_label.setFixedSize(_ALBUM_ARTIST_TAB_ART_PX, _ALBUM_ARTIST_TAB_ART_PX)
        self._album_cover_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._album_cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._album_cover_label.setStyleSheet("background-color: transparent; border: none;")
        self._album_cover_label.setScaledContents(False)
        self._album_cover_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._album_cover_pixmap = None  # Mobile / default full-size for 120px label + "has art" checks
        self._album_cover_lightbox_pixmap = None  # Full-screen lightbox (optional HQ from main window)
        self._album_cover_tooltip_frame = QFrame(self._album_cover_label)
        self._album_cover_tooltip_frame.setObjectName("albumArtistSupportCoverTooltip")
        self._album_cover_tooltip_frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._album_cover_tooltip_frame.setGeometry(0, 92, _ALBUM_ARTIST_TAB_ART_PX, 28)
        self._album_cover_tooltip_frame.hide()
        _tt_lyt = QHBoxLayout(self._album_cover_tooltip_frame)
        _tt_lyt.setContentsMargins(6, 4, 6, 4)
        _tt_lyt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._album_cover_tooltip_label = QLabel("Click to view full size", self._album_cover_tooltip_frame)
        self._album_cover_tooltip_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        _tt_lyt.addWidget(self._album_cover_tooltip_label)
        self._album_cover_label.installEventFilter(self)
        album_lyt.addWidget(_album_artist_tab_art_band(album_page, self._album_cover_label))

        album_text_wrap = QWidget(album_page)
        album_text_lyt = QVBoxLayout(album_text_wrap)
        album_text_lyt.setContentsMargins(8, 0, 8, 0)
        album_text_lyt.setSpacing(0)
        self._album_label = LinkableTextEdit(album_text_wrap)
        self._album_label.setReadOnly(True)
        self._album_label.setFrameShape(QFrame.Shape.NoFrame)
        self._album_label.setFrameShadow(QFrame.Shadow.Plain)
        self._album_label.setMinimumHeight(40)
        self._album_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._album_label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._album_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._album_label.document().setDocumentMargin(0)
        album_text_lyt.addWidget(self._album_label)
        album_lyt.addWidget(album_text_wrap)
        self._album_scroll = QScrollArea(self._container)
        self._album_scroll.setWidgetResizable(True)
        self._album_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._album_scroll.setFrameShadow(QFrame.Shadow.Plain)
        self._album_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._album_scroll.setWidget(album_page)
        self._stack.addWidget(self._album_scroll)

        # Page 1: Artist (scroll + image, name, location, bio, links)
        artist_page = QWidget()
        artist_lyt = QVBoxLayout(artist_page)
        artist_lyt.setContentsMargins(0, 4, 0, 8)  # Horizontal inset only on text block (art uses full default width)
        artist_lyt.setSpacing(6)
        artist_lyt.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._artist_image_label = QLabel(artist_page)
        self._artist_image_label.setFixedSize(_ALBUM_ARTIST_TAB_ART_PX, _ALBUM_ARTIST_TAB_ART_PX)
        self._artist_image_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._artist_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._artist_image_label.setStyleSheet("background-color: transparent; border: none;")
        self._artist_image_label.setScaledContents(False)
        self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._artist_image_pixmap = None  # Full-size pixmap for lightbox (display is scaled 120x120)
        # "Click to view full size" tooltip on hover (same as ArtistInfoPopup)
        self._artist_image_tooltip_frame = QFrame(self._artist_image_label)
        self._artist_image_tooltip_frame.setObjectName("albumArtistSupportImageTooltip")
        self._artist_image_tooltip_frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._artist_image_tooltip_frame.setGeometry(0, 92, _ALBUM_ARTIST_TAB_ART_PX, 28)
        self._artist_image_tooltip_frame.hide()
        tt_lyt = QHBoxLayout(self._artist_image_tooltip_frame)
        tt_lyt.setContentsMargins(6, 4, 6, 4)
        tt_lyt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._artist_image_tooltip_label = QLabel("Click to view full size", self._artist_image_tooltip_frame)
        self._artist_image_tooltip_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        tt_lyt.addWidget(self._artist_image_tooltip_label)
        self._artist_image_label.installEventFilter(self)
        artist_lyt.addWidget(_album_artist_tab_art_band(artist_page, self._artist_image_label))
        artist_body_wrap = QWidget(artist_page)
        artist_body_lyt = QVBoxLayout(artist_body_wrap)
        artist_body_lyt.setContentsMargins(8, 0, 8, 0)
        artist_body_lyt.setSpacing(6)
        self._artist_name_label = QLabel(artist_body_wrap)
        self._artist_name_label.setWordWrap(True)
        self._artist_name_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._artist_name_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        artist_body_lyt.addWidget(self._artist_name_label)
        self._artist_location_label = QLabel(artist_body_wrap)
        self._artist_location_label.setWordWrap(True)
        self._artist_location_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._artist_location_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        artist_body_lyt.addWidget(self._artist_location_label)
        self._artist_bio_label = LinkableTextEdit(artist_body_wrap)
        self._artist_bio_label.setReadOnly(True)
        self._artist_bio_label.setFrameShape(QFrame.Shape.NoFrame)
        self._artist_bio_label.setFrameShadow(QFrame.Shadow.Plain)
        self._artist_bio_label.setMinimumHeight(40)
        self._artist_bio_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._artist_bio_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        artist_body_lyt.addWidget(self._artist_bio_label)
        self._artist_links_widget = QWidget(artist_body_wrap)
        self._artist_links_layout = QVBoxLayout(self._artist_links_widget)
        self._artist_links_layout.setContentsMargins(0, 4, 0, 0)
        artist_body_lyt.addWidget(self._artist_links_widget)
        self._artist_shows_label = LinkableTextEdit(artist_body_wrap)
        self._artist_shows_label.setReadOnly(True)
        self._artist_shows_label.setFrameShape(QFrame.Shape.NoFrame)
        self._artist_shows_label.setFrameShadow(QFrame.Shadow.Plain)
        self._artist_shows_label.setMinimumHeight(24)
        self._artist_shows_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._artist_shows_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        artist_body_lyt.addWidget(self._artist_shows_label)
        artist_lyt.addWidget(artist_body_wrap)
        # No stretch: content (bio + links + shows) flows in one block and scroll area sizes to it
        self._artist_scroll = QScrollArea(self._container)
        self._artist_scroll.setWidgetResizable(True)
        self._artist_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._artist_scroll.setFrameShadow(QFrame.Shadow.Plain)
        self._artist_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._artist_scroll.setWidget(artist_page)
        self._stack.addWidget(self._artist_scroll)

        # Loading overlay over whole content (stack) so switching tabs during load doesn't show stale content
        self._loading_overlay = QFrame(self._container)
        self._loading_overlay.setObjectName("albumArtistSupportLoadingOverlay")
        self._loading_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        overlay_lyt = QVBoxLayout(self._loading_overlay)
        overlay_lyt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_label = QLabel("Updating…", self._loading_overlay)
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        overlay_lyt.addWidget(self._loading_label)
        self._loading_overlay.hide()

        # Page 2: Support (QTextBrowser)
        support_page = QWidget()
        support_lyt = QVBoxLayout(support_page)
        support_lyt.setContentsMargins(8, 6, 8, 8)
        self._support_label = QTextBrowser(support_page)
        self._support_label.setOpenExternalLinks(True)
        self._support_label.setReadOnly(True)
        self._support_label.setFrameShape(QFrame.Shape.NoFrame)
        self._support_label.setFrameShadow(QFrame.Shadow.Plain)
        self._support_label.setMinimumHeight(50)
        self._support_label.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._support_label.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._support_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._support_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._support_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._support_label.document().setDocumentMargin(0)
        support_lyt.addWidget(self._support_label)
        self._stack.addWidget(support_page)

        main_lyt = QVBoxLayout(self)
        main_lyt.setContentsMargins(0, 0, 0, 0)
        main_lyt.addWidget(self._container)

        self.setMinimumSize(_ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH, _ALBUM_ARTIST_SUPPORT_MIN_HEIGHT)
        self.setMaximumSize(16777215, 16777215)
        self.resize(_ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH, _ALBUM_ARTIST_SUPPORT_DEFAULT_HEIGHT)
        self._album_page_vscroll = self._album_scroll.verticalScrollBar()
        self._artist_page_vscroll = self._artist_scroll.verticalScrollBar()
        self._support_page_vscroll = self._support_label.verticalScrollBar()
        for vs in (self._album_page_vscroll, self._artist_page_vscroll, self._support_page_vscroll):
            vs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._container.installEventFilter(self)
        for btn in (self._tab_album_btn, self._tab_artist_btn, self._tab_support_btn):
            btn.installEventFilter(self)
            btn.clicked.connect(lambda checked, b=btn: self._on_tab_clicked(b))
        for w in (
            self._album_cover_label,
            self._artist_image_label,
            self._album_page_vscroll,
            self._artist_page_vscroll,
            self._support_page_vscroll,
        ):
            w.installEventFilter(self)
        self._apply_theme()
        self._album_artist_update_tab_focus_chain()
        _esc_album = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        # WindowShortcut: works once popup is activated (_album_artist_activate_for_keyboard); avoids stealing Esc from the web view when the main window has focus.
        _esc_album.setContext(Qt.ShortcutContext.WindowShortcut)
        _esc_album.activated.connect(self._album_artist_esc_shortcut)
        self._album_artist_esc_shortcut_obj = _esc_album
        install_info_popup_copy_shortcut(self)
        _info_popup_create_resize_grips(self)
        self.hide()

    def switch_to_album_tab(self):
        """Switch to Album tab without moving or closing the popup (e.g. when Album Info button is clicked while on Artist/Support tab)."""
        self._stack.setCurrentIndex(self.TAB_ALBUM)
        self._tab_album_btn.setChecked(True)
        self._tab_artist_btn.setChecked(False)
        self._tab_support_btn.setChecked(False)
        self._album_artist_update_tab_focus_chain()

    def switch_to_artist_tab(self):
        """Switch to Artist tab without moving or closing the popup (e.g. when Artist Info is clicked in fan menu while on Album/Support tab)."""
        self._stack.setCurrentIndex(self.TAB_ARTIST)
        self._tab_album_btn.setChecked(False)
        self._tab_artist_btn.setChecked(True)
        self._tab_support_btn.setChecked(False)
        self._album_artist_update_tab_focus_chain()

    def _on_tab_clicked(self, btn):
        if getattr(self, "_popup_url_loading", False):
            return  # Prevent switching tabs while a URL is loading / content is updating
        if btn == self._tab_album_btn:
            self._stack.setCurrentIndex(self.TAB_ALBUM)
            self._tab_album_btn.setChecked(True)
            self._tab_artist_btn.setChecked(False)
            self._tab_support_btn.setChecked(False)
        elif btn == self._tab_artist_btn:
            self._stack.setCurrentIndex(self.TAB_ARTIST)
            self._tab_album_btn.setChecked(False)
            self._tab_artist_btn.setChecked(True)
            self._tab_support_btn.setChecked(False)
        elif btn == self._tab_support_btn:
            self._stack.setCurrentIndex(self.TAB_SUPPORT)
            self._tab_album_btn.setChecked(False)
            self._tab_artist_btn.setChecked(False)
            self._tab_support_btn.setChecked(True)
        self._album_artist_update_tab_focus_chain()

    def _album_artist_esc_shortcut(self):
        lb = getattr(self, "_album_artist_active_lightbox", None)
        if lb is not None and lb.isVisible():
            lb.close()
            return
        if self.isVisible():
            self.hide_popup()

    def _visible_tab_buttons_ordered(self):
        out = [self._tab_album_btn, self._tab_artist_btn]
        if self._tab_support_btn.isVisible():
            out.append(self._tab_support_btn)
        return out

    def _focus_tab_button_for_current_page(self):
        idx = self._stack.currentIndex()
        if idx == self.TAB_ALBUM:
            self._tab_album_btn.setFocus(Qt.FocusReason.TabFocusReason)
        elif idx == self.TAB_ARTIST:
            self._tab_artist_btn.setFocus(Qt.FocusReason.TabFocusReason)
        elif idx == self.TAB_SUPPORT:
            self._tab_support_btn.setFocus(Qt.FocusReason.TabFocusReason)

    def _album_artist_restore_mouse_interaction_focus(self):
        """After raise_/activateWindow from mouse hover, Qt may focus the close button and show a focus ring.
        Move focus to the current tab with PopupFocusReason (no keyboard ring) unless the user Tab'd to close."""
        if not self.isVisible():
            return
        close = getattr(self, "_track_info_close_btn", None)
        fw = QApplication.focusWidget()
        if close is not None and fw is close and close.property("keyboardFocus") is True:
            return
        try:
            had = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            if had:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            win = getattr(self, "_main_window", None)
            dlg = getattr(win, "_image_viewer_dialog", None) if win else None
            if dlg is not None and getattr(dlg, "isVisible", lambda: False)():
                try:
                    if self.parentWidget() is dlg or dlg.isAncestorOf(self):
                        dlg.raise_()
                        dlg.activateWindow()
                except Exception:
                    pass
            self.raise_()
            self.activateWindow()
            idx = self._stack.currentIndex()
            if idx == self.TAB_ARTIST:
                self._tab_artist_btn.setFocus(Qt.FocusReason.PopupFocusReason)
            elif idx == self.TAB_SUPPORT:
                self._tab_support_btn.setFocus(Qt.FocusReason.PopupFocusReason)
            else:
                self._tab_album_btn.setFocus(Qt.FocusReason.PopupFocusReason)
            if had:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        except RuntimeError:
            pass

    def _focus_next_tab_button(self, direction: int):
        """direction +1 = next (e.g. Right in LTR), -1 = previous."""
        buttons = self._visible_tab_buttons_ordered()
        if not buttons:
            return
        fw = QApplication.focusWidget()
        try:
            cur = buttons.index(fw) if fw in buttons else 0
        except ValueError:
            cur = 0
        nxt = (cur + direction) % len(buttons)
        btn = buttons[nxt]
        btn.setFocus(Qt.FocusReason.TabFocusReason)
        self._on_tab_clicked(btn)

    def _handle_tab_strip_key(self, obj, event: QKeyEvent) -> bool:
        key = event.key()
        mods = event.modifiers()
        if mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            return False
        if mods != Qt.KeyboardModifier.NoModifier:
            return False
        ld = self.layoutDirection()
        toward_next = Qt.Key.Key_Right if ld == Qt.LayoutDirection.LeftToRight else Qt.Key.Key_Left
        toward_prev = Qt.Key.Key_Left if ld == Qt.LayoutDirection.LeftToRight else Qt.Key.Key_Right
        if key == Qt.Key.Key_Down:
            self._move_focus_from_tabs_to_content()
            return True
        if key == toward_next:
            self._focus_next_tab_button(1)
            return True
        if key == toward_prev:
            self._focus_next_tab_button(-1)
            return True
        return False

    def _album_artist_focus_chain_for_current_tab(self):
        """Ordered focus targets: optional image/cover, then page vertical scrollbar (text stays mouse-only)."""
        idx = self._stack.currentIndex()
        chain = []
        if idx == self.TAB_ALBUM:
            if (
                self._album_cover_label.isVisible()
                and self._album_cover_label.focusPolicy() != Qt.FocusPolicy.NoFocus
                and getattr(self, "_album_cover_pixmap", None)
                and not self._album_cover_pixmap.isNull()
            ):
                chain.append(self._album_cover_label)
            chain.append(self._album_page_vscroll)
            return chain
        if idx == self.TAB_ARTIST:
            if (
                self._artist_image_label.isVisible()
                and self._artist_image_label.focusPolicy() != Qt.FocusPolicy.NoFocus
                and getattr(self, "_artist_image_pixmap", None)
                and not self._artist_image_pixmap.isNull()
            ):
                chain.append(self._artist_image_label)
            chain.append(self._artist_page_vscroll)
            return chain
        if idx == self.TAB_SUPPORT:
            return [self._support_page_vscroll]
        return []

    def _move_focus_from_tabs_to_content(self):
        idx = self._stack.currentIndex()
        if idx == self.TAB_ALBUM:
            if (
                self._album_cover_label.isVisible()
                and getattr(self, "_album_cover_pixmap", None)
                and not self._album_cover_pixmap.isNull()
            ):
                self._album_cover_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self._album_cover_label.setFocus(Qt.FocusReason.TabFocusReason)
            else:
                self._album_page_vscroll.setFocus(Qt.FocusReason.TabFocusReason)
            return
        if idx == self.TAB_ARTIST:
            if (
                self._artist_image_label.isVisible()
                and getattr(self, "_artist_image_pixmap", None)
                and not self._artist_image_pixmap.isNull()
            ):
                self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                self._artist_image_label.setFocus(Qt.FocusReason.TabFocusReason)
            else:
                self._artist_page_vscroll.setFocus(Qt.FocusReason.TabFocusReason)
            return
        if idx == self.TAB_SUPPORT:
            self._support_page_vscroll.setFocus(Qt.FocusReason.TabFocusReason)
            return

    def _album_artist_activate_for_keyboard(self):
        if not self.isVisible():
            return
        had = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if had:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.raise_()
        self.activateWindow()
        self._focus_tab_button_for_current_page()

    def _album_artist_update_tab_focus_chain(self):
        """Tab order: tab buttons → close → image (if any) → page scrollbar → wrap to first tab."""
        try:
            tabs = self._visible_tab_buttons_ordered()
            if not tabs:
                return
            for i in range(len(tabs) - 1):
                QWidget.setTabOrder(tabs[i], tabs[i + 1])
            QWidget.setTabOrder(tabs[-1], self._track_info_close_btn)
            chain = self._album_artist_focus_chain_for_current_tab()
            prev = self._track_info_close_btn
            for w in chain:
                QWidget.setTabOrder(prev, w)
                prev = w
            if chain:
                QWidget.setTabOrder(chain[-1], tabs[0])
        except RuntimeError:
            pass

    def _album_artist_handle_content_key(self, obj, event: QKeyEvent) -> bool:
        key = event.key()
        mods = event.modifiers()
        if mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return False

        shift_tab = key == Qt.Key.Key_Backtab or (
            key == Qt.Key.Key_Tab and bool(mods & Qt.KeyboardModifier.ShiftModifier)
        )
        if shift_tab:
            self._focus_tab_button_for_current_page()
            return True

        if mods != Qt.KeyboardModifier.NoModifier:
            return False

        if key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # If the lightbox just closed, swallow activation keys briefly so key-repeat
            # doesn't immediately reopen it (appears as a "flash" instead of close).
            if (time.monotonic() - float(getattr(self, "_album_artist_lightbox_closed_at", 0.0) or 0.0)) < 0.25:
                return True
            if obj is self._album_cover_label:
                if getattr(self, "_album_cover_pixmap", None) and not self._album_cover_pixmap.isNull():
                    self._show_album_cover_overlay()
                    return True
            if obj is self._artist_image_label:
                if getattr(self, "_artist_image_pixmap", None) and not self._artist_image_pixmap.isNull():
                    self._show_artist_image_overlay()
                    return True

        chain = self._album_artist_focus_chain_for_current_tab()
        try:
            ci = chain.index(obj)
        except ValueError:
            ci = -1

        if key == Qt.Key.Key_Down and ci >= 0 and isinstance(obj, QLabel):
            if ci + 1 < len(chain):
                chain[ci + 1].setFocus(Qt.FocusReason.TabFocusReason)
                return True
            return False

        if key == Qt.Key.Key_Up and ci >= 0:
            if isinstance(obj, QScrollBar):
                if obj.value() > obj.minimum():
                    return False
            if ci > 0:
                chain[ci - 1].setFocus(Qt.FocusReason.TabFocusReason)
                return True
            self._focus_tab_button_for_current_page()
            return True

        return False

    def _album_artist_set_vscroll_kb_focus_ring(self, vscroll, *, keyboard: bool):
        """QSS ring uses dynamic property albumArtistKbScrollFocus=yes only for keyboard/programmatic focus."""
        try:
            vscroll.setProperty("albumArtistKbScrollFocus", "yes" if keyboard else "no")
            vscroll.style().unpolish(vscroll)
            vscroll.style().polish(vscroll)
        except RuntimeError:
            pass

    def _apply_theme(self):
        """Apply theme (container, title bar, tab buttons, scrollbars) to match TrackInfoPopup/ArtistInfoPopup."""
        p = _get_palette_for_delegate(self) or _get_palette_from_widget(self)
        if not p:
            p = {}
        bg_main = p.get("bg_main", "#2b2b2b")
        bg_hover = p.get("bg_hover", "#3a3a3a")
        bg_pressed = p.get("bg_pressed", "#4a4a4a")
        text_primary = p.get("text_primary", "#e0e0e0")
        icon_color = p.get("icon_default", text_primary)
        border = _themed_panel_outline(bg_main)
        accent = p.get("accent", "#4a90e2")
        scroll_handle = accent
        scroll_handle_hover = p.get("accent_hover", accent)
        scroll_handle_pressed = p.get("accent_hover", accent)
        self._container.setStyleSheet(
            f"QFrame#albumArtistSupportContainer {{ background-color: {bg_main}; border: 1px solid {border}; border-radius: 6px; }}"
        )
        self._title_bar.setStyleSheet(
            f"QFrame#albumArtistSupportTitleBar {{ background-color: {bg_main}; border: none; border-top-left-radius: 6px; border-top-right-radius: 6px; }}"
        )
        tab_style = (
            f"QPushButton#albumArtistSupportTabAlbum, QPushButton#albumArtistSupportTabArtist, QPushButton#albumArtistSupportTabSupport {{ background-color: transparent; color: {text_primary}; border: 1px solid {bg_main}; border-radius: 3px; font-size: 12px; padding: 4px 8px; outline: none; }} "
            f"QPushButton#albumArtistSupportTabAlbum:hover, QPushButton#albumArtistSupportTabArtist:hover, QPushButton#albumArtistSupportTabSupport:hover {{ background-color: transparent; border: 1px solid {accent}; border-radius: 3px; }} "
            f"QPushButton#albumArtistSupportTabAlbum:checked, QPushButton#albumArtistSupportTabArtist:checked, QPushButton#albumArtistSupportTabSupport:checked {{ color: {accent}; background-color: transparent; border: 1px solid {accent}; border-radius: 3px; }} "
            f"QPushButton#albumArtistSupportTabAlbum:checked:hover, QPushButton#albumArtistSupportTabArtist:checked:hover, QPushButton#albumArtistSupportTabSupport:checked:hover {{ color: {accent}; background-color: transparent; border: 1px solid {accent}; border-radius: 3px; }} "
            f"QPushButton#albumArtistSupportTabAlbum:focus[keyboardFocus=\"true\"], QPushButton#albumArtistSupportTabArtist:focus[keyboardFocus=\"true\"], QPushButton#albumArtistSupportTabSupport:focus[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; }}"
        )
        for btn in (self._tab_album_btn, self._tab_artist_btn):
            btn.setStyleSheet(tab_style)
        # Support: extra horizontal padding so 2px focus border does not crowd the label (longer word than Album/Artist).
        self._tab_support_btn.setStyleSheet(
            tab_style
            + (
                f"QPushButton#albumArtistSupportTabSupport {{ padding: 4px 10px; }} "
                f"QPushButton#albumArtistSupportTabSupport:hover {{ padding: 4px 10px; }} "
                f"QPushButton#albumArtistSupportTabSupport:checked {{ padding: 4px 10px; }} "
                f"QPushButton#albumArtistSupportTabSupport:checked:hover {{ padding: 4px 10px; }} "
                f"QPushButton#albumArtistSupportTabSupport:focus[keyboardFocus=\"true\"] {{ padding: 4px 10px; }}"
            )
        )
        if getattr(self, "_track_info_close_btn", None):
            # Close button: same as TrackInfoPopup — accent ring only when keyboardFocus (Tab/Backtab), not on mouse/activation.
            self._track_info_close_btn.setStyleSheet(
                f"QPushButton {{ background-color: transparent; border: none; color: {text_primary}; }} "
                f"QPushButton:focus {{ outline: none; border: none; background-color: transparent; color: {text_primary}; }} "
                f"QPushButton:focus[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; color: {text_primary}; }} "
                f"QPushButton:hover {{ background-color: #ff4444; border-radius: 3px; color: #ffffff; }} "
                f"QPushButton:hover:focus, QPushButton:focus:hover {{ outline: none; border: none; background-color: #ff4444; border-radius: 3px; color: #ffffff; }} "
                f"QPushButton:hover:focus[keyboardFocus=\"true\"], QPushButton:focus:hover[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; background-color: #ff4444; color: #ffffff; }} "
                f"QPushButton:pressed {{ background-color: #e63b3b; color: #ffffff; }} "
                f"QPushButton:pressed:focus, QPushButton:focus:pressed {{ outline: none; border: none; background-color: #e63b3b; color: #ffffff; }} "
                f"QPushButton:pressed:focus[keyboardFocus=\"true\"], QPushButton:focus:pressed[keyboardFocus=\"true\"] {{ outline: none; border: 2px solid {accent}; border-radius: 3px; background-color: #e63b3b; color: #ffffff; }}"
            )
            self._album_artist_close_icon_color = icon_color
            if HAS_QT_AWESOME:
                try:
                    icon = get_icon("close", color=icon_color)
                    if icon:
                        self._track_info_close_btn.setIcon(icon)
                except Exception:
                    pass
        self._stack.setStyleSheet(f"QStackedWidget {{ background-color: {bg_main}; border: none; }}")
        text_edit_ss = (
            f"QTextEdit {{ color: {text_primary}; background-color: transparent; font-size: 11px; line-height: 1.4; border: none; padding: 0px; }} "
            f"QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }} "
            f"QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }} "
            f"QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }} "
            f"QScrollBar::handle:vertical:pressed {{ background-color: {scroll_handle_pressed}; }} "
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }} "
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
        )
        self._album_label.setStyleSheet(text_edit_ss)
        sb_ss = (
            f"QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }} "
            f"QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }} "
            f"QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }} "
            f"QScrollBar:vertical:focus[albumArtistKbScrollFocus=\"yes\"] {{ outline: none; border: 1px solid {accent}; border-radius: 5px; }} "
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }} "
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
        )
        self._support_label.setStyleSheet(
            f"QTextBrowser {{ color: {text_primary}; background-color: transparent; font-size: 11px; line-height: 1.4; border: none; padding: 0px; }} {sb_ss}"
        )
        self._artist_bio_label.setStyleSheet(text_edit_ss)
        scroll_area_ss = (
            f"QScrollArea {{ background-color: {bg_main}; border: none; }} "
            f"QScrollArea > QWidget#qt_scrollarea_viewport {{ background-color: {bg_main}; border: none; }} "
            f"QScrollBar:vertical {{ background-color: {bg_main}; width: 10px; margin: 0px; border: none; }} "
            f"QScrollBar::handle:vertical {{ background-color: {scroll_handle}; min-height: 24px; border-radius: 2px; margin: 2px 3px; }} "
            f"QScrollBar::handle:vertical:hover {{ background-color: {scroll_handle_hover}; margin: 2px 2px; border-radius: 3px; }} "
            f"QScrollBar:vertical:focus[albumArtistKbScrollFocus=\"yes\"] {{ outline: none; border: 1px solid {accent}; border-radius: 5px; }} "
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }} "
            f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}"
        )
        self._artist_scroll.setStyleSheet(scroll_area_ss)
        if self._artist_scroll.viewport():
            self._artist_scroll.viewport().setStyleSheet(f"background-color: {bg_main}; border: none;")
        self._album_scroll.setStyleSheet(scroll_area_ss)
        if self._album_scroll.viewport():
            self._album_scroll.viewport().setStyleSheet(f"background-color: {bg_main}; border: none;")
        self._artist_name_label.setStyleSheet(
            f"QLabel {{ color: {accent}; font-size: 14px; font-weight: bold; background-color: transparent; border: none; }}"
        )
        self._artist_location_label.setStyleSheet(
            f"QLabel {{ color: {text_primary}; font-size: 11px; background-color: transparent; border: none; }}"
        )
        if getattr(self, "_loading_overlay", None):
            self._loading_overlay.setStyleSheet(
                f"QFrame#albumArtistSupportLoadingOverlay {{ background-color: rgba(0,0,0,0.6); border: none; }} "
                f"QLabel {{ color: {text_primary}; font-size: 12px; background: transparent; border: none; }}"
            )
            if getattr(self, "_loading_label", None):
                self._loading_label.setStyleSheet(f"color: {text_primary}; font-size: 12px; background: transparent; border: none;")
        if getattr(self, "_artist_image_tooltip_frame", None):
            tt_bg = p.get("bg_main", "#2b2b2b")
            tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
            self._artist_image_tooltip_frame.setStyleSheet(
                f"QFrame#albumArtistSupportImageTooltip {{ background-color: {tt_bg}; color: {tt_text}; "
                f"border: 1px solid {accent}; border-radius: 3px; }}"
            )
            if getattr(self, "_artist_image_tooltip_label", None):
                self._artist_image_tooltip_label.setStyleSheet(f"color: {tt_text}; font-size: 11px; background: transparent; border: none;")
        if getattr(self, "_album_cover_tooltip_frame", None):
            tt_bg = p.get("bg_main", "#2b2b2b")
            tt_text = "#ffffff" if _hex_luminance(tt_bg) <= 0.5 else "#1e1e1e"
            self._album_cover_tooltip_frame.setStyleSheet(
                f"QFrame#albumArtistSupportCoverTooltip {{ background-color: {tt_bg}; color: {tt_text}; "
                f"border: 1px solid {accent}; border-radius: 3px; }}"
            )
            if getattr(self, "_album_cover_tooltip_label", None):
                self._album_cover_tooltip_label.setStyleSheet(f"color: {tt_text}; font-size: 11px; background: transparent; border: none;")
        try:
            self._album_cover_label.setStyleSheet(
                f"QLabel {{ background-color: transparent; border: none; }} QLabel:focus {{ border: 2px solid {accent}; border-radius: 4px; }}"
            )
            self._artist_image_label.setStyleSheet(
                f"QLabel {{ background-color: transparent; border: none; }} QLabel:focus {{ border: 2px solid {accent}; border-radius: 4px; }}"
            )
        except RuntimeError:
            pass

    def show_loading(self):
        """Show loading overlay over whole popup content and block tab switching until hide_loading."""
        if not getattr(self, "_loading_overlay", None):
            return
        self._popup_url_loading = True
        self._loading_overlay.setGeometry(self._container.rect())
        self._loading_overlay.raise_()
        self._loading_overlay.show()

    def hide_loading(self):
        """Hide loading overlay and allow tab switching again."""
        self._popup_url_loading = False
        if getattr(self, "_loading_overlay", None):
            self._loading_overlay.hide()

    def _title_bar_press(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def _title_bar_move(self, event):
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_start_pos)
            event.accept()

    def _title_bar_release(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()

    def _pause_hover_activate_for_lightbox(self):
        """Stop hover polling / raise-activate while the full-screen image lightbox is open (avoids fighting its z-order)."""
        t = getattr(self, "_hover_activate_timer", None)
        if t is not None and t.isActive():
            t.stop()

    def _refocus_after_lightbox(self):
        """Refocus this popup after the artist image lightbox closes so hover states work without a click."""
        if not self.isVisible():
            return
        win = getattr(self, "_main_window", None)
        dlg = getattr(win, "_image_viewer_dialog", None) if win else None
        if dlg is not None and getattr(dlg, "isVisible", lambda: False)():
            try:
                if self.parentWidget() is dlg or dlg.isAncestorOf(self):
                    dlg.raise_()
                    dlg.activateWindow()
            except Exception:
                pass
        self.raise_()
        had_show_without = self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        if had_show_without:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.activateWindow()
        # Move focus to a stable popup control (tab) instead of leaving it on the image trigger.
        self._focus_tab_button_for_current_page()
        if had_show_without:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

    def _album_artist_on_image_lightbox_closed(self):
        """Clear lightbox ref, re-enable popup Esc shortcut, then refocus the popup (called from ArtistImageLightbox)."""
        self._album_artist_active_lightbox = None
        self._album_artist_lightbox_closed_at = time.monotonic()
        win = getattr(self, "_main_window", None)
        if win is not None:
            try:
                dlg = getattr(win, "_image_viewer_dialog", None)
                if dlg is not None and dlg.isVisible():
                    # Briefly ignore IV ✕ / Esc-close so a stray release after modal teardown cannot close the viewer.
                    win._image_viewer_ignore_close_until = time.monotonic() + 0.28
            except Exception:
                pass
        esc = getattr(self, "_album_artist_esc_shortcut_obj", None)
        if esc is not None:
            esc.setEnabled(True)
        t = getattr(self, "_hover_activate_timer", None)
        if t is not None and self.isVisible():
            t.start()
        QTimer.singleShot(0, self._refocus_after_lightbox)

    def _show_artist_image_overlay(self):
        """Show artist image in full-screen lightbox (same as ArtistInfoPopup). Click or Escape to close."""
        pm = getattr(self, "_artist_image_lightbox_pixmap", None) or getattr(self, "_artist_image_pixmap", None)
        if not pm or pm.isNull():
            return
        screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) if self.window() else None
        if not screen:
            screen = QApplication.primaryScreen()
        geom = screen.availableGeometry() if screen else QRect(0, 0, 800, 600)
        if getattr(self, "_artist_image_tooltip_frame", None):
            self._artist_image_tooltip_frame.hide()
        self._pause_hover_activate_for_lightbox()
        esc = getattr(self, "_album_artist_esc_shortcut_obj", None)
        if esc is not None:
            esc.setEnabled(False)
        lb_parent = _image_viewer_dialog_for_modal_lightbox(self)
        lightbox = ArtistImageLightbox(
            pm, parent=lb_parent, on_close=self._album_artist_on_image_lightbox_closed, content_kind="artist"
        )
        self._album_artist_active_lightbox = lightbox
        lightbox.setGeometry(geom)
        lightbox.show()
        lightbox.raise_()
        lightbox.activateWindow()
        lightbox.setFocus(Qt.FocusReason.PopupFocusReason)

    def _show_album_cover_overlay(self):
        """Show album cover in full-screen lightbox. Mobile cache for speed; optional HQ when General setting on."""
        screen = QApplication.screenAt(self.mapToGlobal(QPoint(0, 0))) if self.window() else None
        if not screen:
            screen = QApplication.primaryScreen()
        geom = screen.availableGeometry() if screen else QRect(0, 0, 800, 600)
        if getattr(self, "_album_cover_tooltip_frame", None):
            self._album_cover_tooltip_frame.hide()
        win = getattr(self, "_main_window", None) or (
            self.window() if hasattr(self, "window") and callable(self.window) else None
        )
        if win is not None and hasattr(win, "_flush_hq_album_refresh_for_viewer"):
            try:
                win._flush_hq_album_refresh_for_viewer()
            except Exception:
                pass
        self._refresh_album_cover_from_main_window()
        lb_pm = getattr(self, "_album_cover_lightbox_pixmap", None)
        if lb_pm is None or lb_pm.isNull():
            lb_pm = getattr(self, "_album_cover_pixmap", None)
        if not lb_pm or lb_pm.isNull():
            return
        self._pause_hover_activate_for_lightbox()
        esc = getattr(self, "_album_artist_esc_shortcut_obj", None)
        if esc is not None:
            esc.setEnabled(False)
        lb_parent = _image_viewer_dialog_for_modal_lightbox(self)
        lightbox = ArtistImageLightbox(
            lb_pm, parent=lb_parent, on_close=self._album_artist_on_image_lightbox_closed, content_kind="album_cover"
        )
        self._album_artist_active_lightbox = lightbox
        lightbox.setGeometry(geom)
        lightbox.show()
        lightbox.raise_()
        lightbox.activateWindow()
        lightbox.setFocus(Qt.FocusReason.PopupFocusReason)

    def _refresh_album_cover_from_main_window(self):
        """Update album cover label from main window cover-art cache (best-effort)."""
        try:
            win = getattr(self, "_main_window", None) or (self.window() if hasattr(self, "window") and callable(self.window) else None)
            cache = getattr(win, "_cover_art_cache", None) if win else None
            url = getattr(win, "_current_cover_art_url", None) if win else None
            pm = cache.get(url) if (cache and url) else None
            if not pm or pm.isNull():
                self._album_cover_pixmap = None
                self._album_cover_lightbox_pixmap = None
                self._album_cover_label.setPixmap(QPixmap())
                self._album_cover_label.setVisible(False)
                self._album_cover_label.setCursor(Qt.CursorShape.ArrowCursor)
                self._album_cover_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                if getattr(self, "_album_cover_tooltip_frame", None):
                    self._album_cover_tooltip_frame.hide()
                return
            self._album_cover_pixmap = pm
            lb_pm = pm
            if win is not None and hasattr(win, "cover_pixmap_for_image_viewer"):
                try:
                    best = win.cover_pixmap_for_image_viewer()
                    if best is not None and not best.isNull():
                        lb_pm = best
                except Exception:
                    pass
            self._album_cover_lightbox_pixmap = lb_pm
            self._album_cover_label.setVisible(True)
            self._album_cover_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._album_cover_label.setPixmap(
                pm.scaled(
                    _ALBUM_ARTIST_TAB_ART_PX,
                    _ALBUM_ARTIST_TAB_ART_PX,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self._album_cover_label.setCursor(Qt.CursorShape.PointingHandCursor)
        except Exception:
            try:
                self._album_cover_pixmap = None
                self._album_cover_lightbox_pixmap = None
                self._album_cover_label.setVisible(False)
                self._album_cover_label.setCursor(Qt.CursorShape.ArrowCursor)
                self._album_cover_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            except Exception:
                pass

    def eventFilter(self, obj, event):
        # Close button: force white icon on red hover background regardless of theme
        if obj is getattr(self, "_track_info_close_btn", None) and HAS_QT_AWESOME:
            if event.type() == QEvent.Type.Enter:
                try:
                    icon = get_icon("close", color="#ffffff")
                    if icon:
                        self._track_info_close_btn.setIcon(icon)
                        self._track_info_close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            elif event.type() == QEvent.Type.Leave:
                try:
                    icon_color = getattr(self, "_album_artist_close_icon_color", "#e0e0e0")
                    icon = get_icon("close", color=icon_color)
                    if icon:
                        self._track_info_close_btn.setIcon(icon)
                        self._track_info_close_btn.setIconSize(QSize(14, 14))
                except Exception:
                    pass
            return False

        if obj == getattr(self, "_artist_image_label", None):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if getattr(self, "_artist_image_pixmap", None) and not self._artist_image_pixmap.isNull():
                    self._show_artist_image_overlay()
                    return True
            elif event.type() == QEvent.Type.FocusIn:
                if getattr(self, "_artist_image_pixmap", None) and getattr(self, "_artist_image_tooltip_frame", None):
                    self._artist_image_tooltip_frame.show()
                    self._artist_image_tooltip_frame.raise_()
            elif event.type() == QEvent.Type.FocusOut:
                if getattr(self, "_artist_image_tooltip_frame", None):
                    self._artist_image_tooltip_frame.hide()
            elif event.type() == QEvent.Type.Enter:
                if getattr(self, "_artist_image_pixmap", None) and getattr(self, "_artist_image_tooltip_frame", None):
                    self._artist_image_tooltip_frame.show()
                    self._artist_image_tooltip_frame.raise_()
            elif event.type() == QEvent.Type.Leave:
                if getattr(self, "_artist_image_tooltip_frame", None):
                    try:
                        if not self._artist_image_label.hasFocus():
                            self._artist_image_tooltip_frame.hide()
                    except RuntimeError:
                        self._artist_image_tooltip_frame.hide()
            if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if self._album_artist_handle_content_key(obj, event):
                    return True
            return False
        if obj == getattr(self, "_album_cover_label", None):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                if getattr(self, "_album_cover_pixmap", None) and not self._album_cover_pixmap.isNull():
                    self._show_album_cover_overlay()
                    return True
            elif event.type() == QEvent.Type.FocusIn:
                if getattr(self, "_album_cover_pixmap", None) and getattr(self, "_album_cover_tooltip_frame", None):
                    self._album_cover_tooltip_frame.show()
                    self._album_cover_tooltip_frame.raise_()
            elif event.type() == QEvent.Type.FocusOut:
                if getattr(self, "_album_cover_tooltip_frame", None):
                    self._album_cover_tooltip_frame.hide()
            elif event.type() == QEvent.Type.Enter:
                if getattr(self, "_album_cover_pixmap", None) and getattr(self, "_album_cover_tooltip_frame", None):
                    self._album_cover_tooltip_frame.show()
                    self._album_cover_tooltip_frame.raise_()
            elif event.type() == QEvent.Type.Leave:
                if getattr(self, "_album_cover_tooltip_frame", None):
                    try:
                        if not self._album_cover_label.hasFocus():
                            self._album_cover_tooltip_frame.hide()
                    except RuntimeError:
                        self._album_cover_tooltip_frame.hide()
            if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if self._album_artist_handle_content_key(obj, event):
                    return True
            return False
        if obj in (self._tab_album_btn, self._tab_artist_btn, self._tab_support_btn):
            if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if self._handle_tab_strip_key(obj, event):
                    return True
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._tab_drag_press_global = event.globalPosition().toPoint()
                self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return False
            if event.type() == QEvent.Type.MouseMove and self._tab_drag_press_global is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    move_dist = (event.globalPosition().toPoint() - self._tab_drag_press_global).manhattanLength()
                    if not self._dragging and move_dist > self._tab_drag_threshold:
                        self._dragging = True
                        self.grabMouse()
                    if self._dragging:
                        self.move(event.globalPosition().toPoint() - self._drag_start_pos)
                        return True
                return False
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if self._dragging:
                    self._dragging = False
                    self._tab_drag_press_global = None
                    self.releaseMouse()
                    return True
                self._tab_drag_press_global = None
                return False
        if obj in (
            self._album_page_vscroll,
            self._artist_page_vscroll,
            self._support_page_vscroll,
        ):
            if event.type() == QEvent.Type.FocusIn and isinstance(event, QFocusEvent):
                kb = event.reason() in (
                    Qt.FocusReason.TabFocusReason,
                    Qt.FocusReason.BacktabFocusReason,
                    Qt.FocusReason.ShortcutFocusReason,
                    Qt.FocusReason.PopupFocusReason,
                )
                self._album_artist_set_vscroll_kb_focus_ring(obj, keyboard=kb)
                return False
            if event.type() == QEvent.Type.FocusOut and isinstance(event, QFocusEvent):
                self._album_artist_set_vscroll_kb_focus_ring(obj, keyboard=False)
                return False
            if event.type() == QEvent.Type.MouseButtonPress:
                self._album_artist_set_vscroll_kb_focus_ring(obj, keyboard=False)
                return False
            if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if self._album_artist_handle_content_key(obj, event):
                    return True
            return False
        return False

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._tab_drag_press_global = None
            if self.mouseGrabber() == self:
                self.releaseMouse()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _set_support_tab(self, html_content=None, force_restyle=False):
        """Set Support tab content. When force_restyle is True (e.g. URL-change refresh), always rebuild HTML with current palette so text/link colors match the new URL even when content is unchanged (fixes stale colors when switching from Artist tab)."""
        if html_content and str(html_content).strip():
            self._tab_support_btn.setVisible(True)
            if not force_restyle and getattr(self, "_supported_by_html_last", None) == html_content:
                return
            self._supported_by_html_last = html_content
            simple_html = _supported_by_html_to_simple_list(html_content)
            if not simple_html.strip():
                simple_html = "<p>Unable to parse supporters.</p>"
            supporter_cta = ""
            album_url = self._get_current_album_url()
            if album_url:
                escaped_url = html.escape(album_url)
                # If fan has purchased this album, thank them instead of CTA (use raw URL for cache lookup)
                purchased = False
                win = getattr(self, "_main_window", None) or (self.window() if hasattr(self, "window") and callable(self.window) else None)
                if win and hasattr(win, "get_fan_account_menu_cached_state"):
                    try:
                        cached = win.get_fan_account_menu_cached_state(album_url)
                    except Exception:
                        cached = None
                    if isinstance(cached, dict):
                        purchased = bool(cached.get("purchased", False))
                if purchased:
                    supporter_cta = f'<p style="margin-top: 0; margin-bottom: 10px;"><a href="{escaped_url}">Thanks for your support!</a></p>'
                else:
                    supporter_cta = f'<p style="margin-top: 0; margin-bottom: 10px;"><a href="{escaped_url}">Become a Supporter</a></p>'
            simple_html = supporter_cta + simple_html
            p = _get_palette_from_widget(self)
            text_primary = p.get("text_primary", "#e0e0e0") if p else "#e0e0e0"
            link_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
            header_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
            style = (f"body {{ color: {text_primary}; font-size: 11px; line-height: 1.4; margin: 0; padding: 0; }} "
                    f"a {{ color: {link_color}; text-decoration: underline; }} "
                    f"p {{ margin: 0 0 8px 0; }} "
                    f".support-header {{ color: {header_color}; font-size: 14px; font-weight: bold; margin-bottom: 10px; margin-top: 0px; }} "
                    f".support-header strong {{ font-weight: bold; }} ")
            wrapped = f'<html><head><style>{style}</style></head><body><div class="supported-by">{simple_html}</div></body></html>'
            self._support_label.setHtml(wrapped)
        else:
            self._tab_support_btn.setVisible(False)
            self._supported_by_html_last = None
        self._album_artist_update_tab_focus_chain()

    def show_info(self, text, global_pos, title="Info", supported_by_html=None, initial_tab='album', link_map=None, keyboard_refocus_widget=None):
        """Show popup with album/support content; then fetch and fill Artist tab for current URL.
        keyboard_refocus_widget: optional widget to refocus with Tab-style ring after close when opened via keyboard."""
        import re as re_module
        if not text or not str(text).strip():
            text = "No album info for this page."
        self._keyboard_refocus_widget = keyboard_refocus_widget
        win = getattr(self, "_main_window", None) or (
            self.window() if hasattr(self, "window") and callable(self.window) else None
        )
        if win is not None and hasattr(win, "_flush_hq_album_refresh_for_viewer"):
            try:
                win._flush_hq_album_refresh_for_viewer()
            except Exception:
                pass
        self._refresh_album_cover_from_main_window()
        self._set_support_tab(supported_by_html)
        if link_map is not None:
            formatted_text = text
            self._link_map = link_map
        else:
            formatted_text, self._link_map = TrackInfoPopup._extract_links_and_format_info(text)
        self._current_text = re_module.sub(r'\s+', ' ', (text or "").replace('&nbsp;', ' ').strip())
        html_content = self._build_album_html(formatted_text)
        self._album_html_last = html_content
        self._album_label.setHtml(html_content)
        QTimer.singleShot(0, self._size_album_label_to_content)
        idx = self.TAB_SUPPORT if (initial_tab == 'support' and self._tab_support_btn.isVisible()) else self.TAB_ALBUM
        self._stack.setCurrentIndex(idx)
        self._tab_album_btn.setChecked(idx == self.TAB_ALBUM)
        self._tab_artist_btn.setChecked(False)
        self._tab_support_btn.setChecked(idx == self.TAB_SUPPORT)
        self._album_artist_update_tab_focus_chain()
        self._move_and_show(global_pos, keyboard_activate=bool(keyboard_refocus_widget))
        self.show_loading()  # Show overlay while Artist tab is fetched (opening from Album Info)
        QTimer.singleShot(50, self._fetch_and_fill_artist_tab)

    def _refresh_album_header_from_main_window(self):
        """Read album title / artist / release date from the active player widget."""
        win = getattr(self, "_main_window", None) or (
            self.window() if hasattr(self, "window") and callable(self.window) else None
        )
        header = {}
        if win:
            for attr in ("regular_player_widget", "mini_player_widget", "micro_player_widget"):
                w = getattr(win, attr, None)
                h = getattr(w, "_current_album_header", None) if w else None
                if isinstance(h, dict) and (h.get("title") or h.get("artist") or h.get("release_date")):
                    header = h
                    break
            if not (header.get("title") or header.get("artist") or header.get("release_date")):
                nano = getattr(win, "nano_player_window", None)
                h = getattr(nano, "_current_album_header", None) if nano else None
                if isinstance(h, dict):
                    header = h
        self._album_header_title = (header or {}).get("title")
        self._album_header_artist = (header or {}).get("artist")
        self._album_header_release_date = (header or {}).get("release_date")

    def _get_current_album_url(self):
        """Return the current album page URL from the main window (for Buy / Become a Supporter links), or None."""
        win = getattr(self, "_main_window", None) or (self.window() if hasattr(self, "window") and callable(self.window) else None)
        if not win or not getattr(win, "web_view", None):
            return None
        try:
            url = win.web_view.url()
            if url and url.toString():
                s = url.toString().strip()
                if s and "bandcamp.com" in s.lower():
                    return s
        except Exception:
            pass
        return None

    def _build_album_html(self, formatted_text):
        """Build album tab HTML using same cleanup/format as TrackInfoPopup (headers, link_map, URLs, paragraph spacing)."""
        self._refresh_album_header_from_main_window()
        p = _get_palette_from_widget(self)
        header_color = p.get("accent", "#e0e0e0") if p else "#e0e0e0"
        link_color = p.get("accent", "#4a9eff") if p else "#4a9eff"
        text_secondary = p.get("text_primary", "#c0c0c0") if p else "#c0c0c0"
        link_map = getattr(self, "_link_map", None) or {}
        header_html = _build_album_tab_header_html(
            getattr(self, "_album_header_title", None),
            getattr(self, "_album_header_artist", None),
            getattr(self, "_album_header_release_date", None),
            header_color,
            text_secondary,
        )
        html_content = _format_album_info_html(formatted_text, link_map, header_color, link_color)
        buy_link = ""
        album_url = self._get_current_album_url()
        if album_url:
            escaped_url = html.escape(album_url)
            # If fan has purchased this album, show ownership label instead of Buy CTA (use raw URL for cache lookup)
            purchased = False
            win = getattr(self, "_main_window", None) or (self.window() if hasattr(self, "window") and callable(self.window) else None)
            if win and hasattr(win, "get_fan_account_menu_cached_state"):
                try:
                    cached = win.get_fan_account_menu_cached_state(album_url)
                except Exception:
                    cached = None
                if isinstance(cached, dict):
                    purchased = bool(cached.get("purchased", False))
                if purchased:
                    buy_link = f'<p style="margin-top: 0; margin-bottom: 10px;"><a href="{escaped_url}" style="color: {link_color}; text-decoration: underline;">You own this album</a></p>'
                else:
                    buy_link = f'<p style="margin-top: 0; margin-bottom: 10px;"><a href="{escaped_url}" style="color: {link_color}; text-decoration: underline;">Buy this Album</a></p>'
        return f'<html><body style="font-size: 11px;">{header_html}{buy_link}{html_content}</body></html>'

    def _size_album_label_to_content(self):
        """Size the album tab text label to its document height so the whole page (cover + text) scrolls together in the scroll area."""
        if not getattr(self, "_album_label", None):
            return
        doc = self._album_label.document()
        doc.setDocumentMargin(0)
        vp = self._album_label.viewport()
        if vp and vp.width() > 0:
            content_width = max(1, vp.width() - 4)
        elif getattr(self, "_album_scroll", None) and self._album_scroll.viewport() and self._album_scroll.viewport().width() > 0:
            # Text may use full widened popup; art stays in the default-width band above.
            content_width = max(1, self._album_scroll.viewport().width() - 16)
        else:
            content_width = max(1, _ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH - 16)
        doc.setTextWidth(content_width)
        content_height = doc.size().height()
        label_h = int(content_height) + 12
        self._album_label.setMinimumHeight(label_h)
        # So the scroll area's widget has a minimum height and shows one scrollbar for cover + text
        if getattr(self, "_album_page", None):
            # cover 120 + top 4 + spacing 6 + label + bottom 8 (match Artist tab tight spacing)
            self._album_page.setMinimumHeight(120 + 4 + 6 + label_h + 8)

    def show_artist_info(
        self,
        bio_dict,
        image_path,
        global_pos,
        album_info=None,
        supported_by_html=None,
        keyboard_refocus_widget=None,
    ):
        """Show popup with Artist tab selected; also populate Album and Support if album_info/supported_by_html provided."""
        if not bio_dict:
            return
        import re as re_module
        self._keyboard_refocus_widget = keyboard_refocus_widget
        self._fill_artist_page(bio_dict, image_path)
        self._refresh_album_cover_from_main_window()
        if album_info and str(album_info).strip():
            self._set_support_tab(supported_by_html)
            formatted_text, self._link_map = TrackInfoPopup._extract_links_and_format_info(album_info)
            self._current_text = re_module.sub(r'\s+', ' ', (album_info or "").replace('&nbsp;', ' ').strip())
            html_content = self._build_album_html(formatted_text)
            self._album_html_last = html_content
            self._album_label.setHtml(html_content)
            QTimer.singleShot(0, self._size_album_label_to_content)
        else:
            self._set_support_tab(supported_by_html)
        self._stack.setCurrentIndex(self.TAB_ARTIST)
        self._tab_album_btn.setChecked(False)
        self._tab_artist_btn.setChecked(True)
        self._tab_support_btn.setChecked(False)
        self._album_artist_update_tab_focus_chain()
        self._move_and_show(global_pos, keyboard_activate=bool(keyboard_refocus_widget))

    def apply_artist_bio_hq_from_disk(self, cache_key, hq_path):
        """After async HQ artist image is saved, upgrade lightbox source if this popup still shows that artist."""
        if not cache_key or not hq_path:
            return
        if getattr(self, "_artist_image_cache_key", None) != cache_key:
            return
        try:
            pm = QPixmap(hq_path)
            if pm.isNull():
                return
            self._artist_image_lightbox_pixmap = pm
            lb = getattr(self, "_album_artist_active_lightbox", None)
            if lb is not None:
                try:
                    from modules.qt_compat import is_qobject_deleted

                    if is_qobject_deleted(lb) or not lb.isVisible():
                        lb = None
                except RuntimeError:
                    lb = None
                if (
                    lb is not None
                    and getattr(lb, "_content_kind", None) == "artist"
                    and hasattr(lb, "set_source_pixmap")
                ):
                    lb.set_source_pixmap(pm)
        except Exception:
            pass

    def _fill_artist_page(self, bio_dict, image_path):
        import html as html_module
        self._artist_image_cache_key = None
        self._artist_image_lightbox_pixmap = None
        bio_url = (bio_dict.get("bioImageUrl") or "").strip()
        if bio_url:
            self._artist_image_cache_key = hashlib.md5(bio_url.encode("utf-8")).hexdigest()
        self._artist_image_label.setPixmap(QPixmap())
        self._artist_image_label.setVisible(bool(image_path))
        self._artist_image_pixmap = None
        if getattr(self, "_artist_image_tooltip_frame", None):
            self._artist_image_tooltip_frame.hide()
        if image_path:
            try:
                pm = QPixmap(image_path)
                if not pm.isNull():
                    self._artist_image_pixmap = pm  # Cached standard file; label uses scaled copy
                    self._artist_image_lightbox_pixmap = pm
                    win = getattr(self, "_main_window", None)
                    if (
                        win
                        and bool(getattr(win, "settings", {}).get("bandcamp_hq_art_in_viewer_and_lightboxes", True))
                        and self._artist_image_cache_key
                    ):
                        try:
                            hq_p = Path(__file__).resolve().parent.parent / "artist_bio" / f"{self._artist_image_cache_key}_hq.jpg"
                            if hq_p.is_file():
                                hpm = QPixmap(str(hq_p))
                                if not hpm.isNull():
                                    self._artist_image_lightbox_pixmap = hpm
                        except Exception:
                            pass
                    self._artist_image_label.setPixmap(
                        pm.scaled(
                            _ALBUM_ARTIST_TAB_ART_PX,
                            _ALBUM_ARTIST_TAB_ART_PX,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                    self._artist_image_label.setCursor(Qt.CursorShape.PointingHandCursor)
                    self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                else:
                    self._artist_image_label.setCursor(Qt.CursorShape.ArrowCursor)
                    self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            except Exception:
                self._artist_image_label.setVisible(False)
                self._artist_image_label.setCursor(Qt.CursorShape.ArrowCursor)
                self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        else:
            self._artist_image_label.setCursor(Qt.CursorShape.ArrowCursor)
            self._artist_image_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        name = (bio_dict.get("bandName") or "").strip()
        location = (bio_dict.get("location") or "").strip()
        bio_text = (bio_dict.get("bioText") or "").strip()
        links = bio_dict.get("links") or []
        p = _get_palette_from_widget(self) or {}
        text_primary = p.get("text_primary", "#e0e0e0")
        link_color = p.get("accent", "#4a90e2")
        self._artist_name_label.setText(html_module.unescape(name) if name else "")
        self._artist_name_label.setVisible(bool(name))
        self._artist_location_label.setText(html_module.unescape(location) if location else "")
        self._artist_location_label.setVisible(bool(location))
        def escape_html(s):
            return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html_parts = []
        if bio_text:
            bio_text = _normalize_artist_bio_text(bio_text)
            if bio_text:
                bio_text = escape_html(bio_text).replace("\n", "<br/>")
                html_parts.append(f'<div style="color: {text_primary}; margin: 0;">{bio_text}</div>')
        if html_parts and links:
            html_parts.append("<br/>")
        for link in links:
            href = (link.get("href") or "").strip()
            text = (link.get("text") or "").strip() or href
            if not href:
                continue
            if not href.startswith("http://") and not href.startswith("https://"):
                href = "https://" + href
            link_text = escape_html(html_module.unescape(text))
            html_parts.append(f'<a href="{href}" style="color: {link_color}; text-decoration: underline;">{link_text}</a><br/>')
        # Shows: one break after links, then heading (same treatment as artist name: 14px, accent, bold), then content with minimal gap
        shows = bio_dict.get("shows") or []
        if shows:
            if html_parts:
                html_parts.append("<br/>")
            # Same header treatment as artist name: accent color, 14px, bold
            html_parts.append(f'<span style="color: {link_color}; font-size: 14px; font-weight: bold;">Shows</span><br/>')
            for s in shows:
                date = (s.get("date") or "").strip()
                venue_href = (s.get("venueHref") or "").strip()
                venue_text = (s.get("venueText") or "").strip() or venue_href
                loc = (s.get("location") or "").strip()
                if not venue_href.startswith("http://") and not venue_href.startswith("https://") and venue_href:
                    venue_href = "https://" + venue_href
                line = escape_html(html_module.unescape(date))
                if venue_href:
                    line += " – <a href=\"" + venue_href + "\" style=\"color: " + link_color + "; text-decoration: underline;\">" + escape_html(html_module.unescape(venue_text)) + "</a>"
                elif venue_text:
                    line += " – " + escape_html(html_module.unescape(venue_text))
                if loc:
                    line += "<br/><span style=\"color: " + text_primary + "; font-size: 10px;\">" + escape_html(html_module.unescape(loc)) + "</span>"
                # Use span + br (no div) so QTextDocument doesn't add block margin between "Shows" and first date
                html_parts.append(f'<span style="line-height: 1.35;">{line}</span><br/>')
        if html_parts:
            self._artist_bio_label.setHtml(f'<div style="color: {text_primary}; line-height: 1.4;">{"".join(html_parts)}</div>')
            self._artist_bio_label.setVisible(True)
            # Size to content so the scroll area scrolls everything (image, name, location, bio, links, shows)
            doc = self._artist_bio_label.document()
            doc.setDocumentMargin(0)
            content_width = max(1, self._artist_bio_label.viewport().width() - 4) if (self._artist_bio_label.viewport() and self._artist_bio_label.viewport().width() > 0) else 234
            doc.setTextWidth(content_width)
            content_height = doc.size().height()
            self._artist_bio_label.setMinimumHeight(int(content_height) + 12)
        else:
            self._artist_bio_label.setVisible(False)
            self._artist_bio_label.setMinimumHeight(40)
        while self._artist_links_layout.count():
            item = self._artist_links_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._artist_links_widget.setVisible(False)
        # Shows are now in _artist_bio_label; keep _artist_shows_label hidden so it takes no space
        self._artist_shows_label.setVisible(False)
        self._artist_shows_label.setMinimumHeight(0)
        self._album_artist_update_tab_focus_chain()

    def _move_and_show(self, global_pos, *, keyboard_activate=False):
        # Parent to the main player window for normal use. While the image viewer is open the main window is
        # hidden — reparenting the Tool popup to it breaks activation (Windows can surface a blank/unthemed
        # main window or confuse z-order). Keep the popup under the image viewer dialog while IV is visible.
        try:
            win = getattr(self, "_main_window", None)
            iv = getattr(win, "_image_viewer_dialog", None) if win else None
            iv_open = iv is not None and getattr(iv, "isVisible", lambda: False)()
            if win is not None:
                if iv_open and iv is not None:
                    if self.parentWidget() is not iv:
                        flags = self.windowFlags()
                        self.setParent(iv)
                        self.setWindowFlags(flags)
                elif self.parentWidget() is not win:
                    flags = self.windowFlags()
                    self.setParent(win)
                    self.setWindowFlags(flags)
        except Exception:
            pass

        screen = QApplication.screenAt(global_pos) if hasattr(QApplication, 'screenAt') else QApplication.primaryScreen()
        if not screen:
            screen = QApplication.primaryScreen()
        screen_geom = screen.availableGeometry() if screen else QRect(0, 0, 500, 500)
        w = self.width()
        h = self.height()
        if w < _ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH or h < _ALBUM_ARTIST_SUPPORT_MIN_HEIGHT:
            w = max(w, _ALBUM_ARTIST_SUPPORT_DEFAULT_WIDTH)
            h = max(h, _ALBUM_ARTIST_SUPPORT_MIN_HEIGHT)
            self.resize(w, h)
        x = global_pos.x() + 12
        y = global_pos.y() + 12
        if x + w > screen_geom.right():
            x = global_pos.x() - w - 12
        if y + h > screen_geom.bottom():
            y = screen_geom.bottom() - h - 12
        self.move(x, y)
        self.show()
        self.raise_()
        _info_popup_update_resize_grips(self)
        _info_popup_raise_resize_grips(self)
        # Image viewer is also top-level + stays-on-top; an extra raise helps z-order when both are visible.
        try:
            win = getattr(self, "_main_window", None)
            if win is not None:
                dlg = getattr(win, "_image_viewer_dialog", None)
                if dlg is not None and getattr(dlg, "isVisible", None) and dlg.isVisible():
                    self.raise_()
        except Exception:
            pass
        if keyboard_activate:
            QTimer.singleShot(0, self._album_artist_activate_for_keyboard)

    def enterEvent(self, event: QEnterEvent):
        """When the user hovers over the popup (and we receive events), focus and raise it."""
        super().enterEvent(event)
        if is_album_artist_image_lightbox_open():
            return
        if self.isVisible() and _info_popup_should_hover_raise(self):
            self.raise_()
            self.activateWindow()
            QTimer.singleShot(0, self._album_artist_restore_mouse_interaction_focus)

    def _check_hover_activate(self):
        """When another app has focus, we don't get mouse events. Poll: if cursor is over this popup, activate so hover states work.
        When a menu (or other popup) is open, yield: don't raise/activate so menu and popup don't fight and flicker. We do not
        change window flags here — setWindowFlags on a visible window can hide/close the window on some platforms."""
        if is_album_artist_image_lightbox_open():
            return
        if not self.isVisible():
            return
        active_popup = QApplication.activePopupWidget()
        if active_popup is not None and active_popup is not self:
            # Another popup (e.g. QMenu) is open — do not raise/activate; let the menu stay on top
            return
        if QApplication.activeWindow() == self:
            return
        pos_local = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos_local):
            return
        if not _info_popup_should_hover_raise(self):
            return
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._album_artist_restore_mouse_interaction_focus)

    def _fetch_and_fill_artist_tab(self):
        """Fetch artist bio for current page URL and fill Artist tab (used when popup was opened from Album/Support)."""
        def _hide_loading():
            try:
                self.hide_loading()
            except (RuntimeError, AttributeError):
                pass
        win = getattr(self, "_main_window", None) or (self.window() if hasattr(self, "window") and callable(self.window) else None)
        if not win or not getattr(win, "get_artist_bio_from_fan_runner", None):
            _hide_loading()
            return
        try:
            url = win.web_view.url().toString().strip() if getattr(win, "web_view", None) and win.web_view else ""
        except Exception:
            url = ""
        if not url or "bandcamp.com" not in url.lower():
            _hide_loading()
            return

        def on_bio(bio_dict):
            if not self.isVisible():
                return
            if not bio_dict:
                _hide_loading()
                return
            img_url = (bio_dict.get("bioImageUrl") or "").strip()

            def apply(path=None):
                if not self.isVisible():
                    return
                try:
                    self._fill_artist_page(bio_dict, path)
                finally:
                    _hide_loading()

            if img_url and getattr(win, "get_or_download_artist_bio_pic", None):
                win.get_or_download_artist_bio_pic(img_url, lambda p: apply(p))
            else:
                apply(None)

        win.get_artist_bio_from_fan_runner(url, on_bio)

    def _pin_album_artist_tab_art_size(self):
        """Keep album/artist tab thumbnails at fixed 120px regardless of popup width."""
        px = _ALBUM_ARTIST_TAB_ART_PX
        for label in (getattr(self, "_album_cover_label", None), getattr(self, "_artist_image_label", None)):
            if label is not None:
                label.setFixedSize(px, px)
                label.setScaledContents(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._pin_album_artist_tab_art_size()
        _info_popup_update_resize_grips(self)
        _info_popup_raise_resize_grips(self)
        if getattr(self, "_loading_overlay", None) and self._loading_overlay.isVisible():
            self._loading_overlay.setGeometry(self._container.rect())
        QTimer.singleShot(0, self._size_album_label_to_content)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_theme()
        self._pin_album_artist_tab_art_size()
        self._hover_activate_timer.start()
        _info_popup_update_resize_grips(self)
        _info_popup_raise_resize_grips(self)

    def hideEvent(self, event):
        self._hover_activate_timer.stop()
        super().hideEvent(event)

    def update_content(self, formatted_text, link_map, title="Info", supported_by_html=None, force_refresh=False):
        """Update album/support in place (e.g. on URL change). If formatted_text is empty, shows placeholder so popup can stay open.
        force_refresh: when True (e.g. from URL-change refresh), always update Album/Support and re-apply theme so header and all tabs stay in sync regardless of which tab is visible."""
        self._set_support_tab(supported_by_html, force_restyle=force_refresh)
        if force_refresh:
            self._apply_theme()
        placeholder = "No album info for this page."
        if not formatted_text or not formatted_text.strip():
            self._link_map = link_map or {}
            body_text = placeholder
            normalized = placeholder
        else:
            self._link_map = link_map or {}
            import re as re_module
            body_text = formatted_text
            normalized = re_module.sub(
                r'\s+', ' ', html.unescape(formatted_text).replace('&nbsp;', ' ').strip()
            )
        # Skip setHtml when body text unchanged (playback polls call this often). Re-setting HTML clears selection.
        if not force_refresh and normalized == getattr(self, '_current_text', None):
            self._refresh_album_cover_from_main_window()
            return
        html_content = self._build_album_html(body_text)
        if html_content == getattr(self, '_album_html_last', None):
            self._current_text = normalized
            self._refresh_album_cover_from_main_window()
            return
        self._current_text = normalized
        self._album_html_last = html_content
        self._album_label.setHtml(html_content)
        QTimer.singleShot(0, self._size_album_label_to_content)
        self._refresh_album_cover_from_main_window()

    def update_artist_content(self, bio_dict, image_path):
        """Update artist tab in place (e.g. on URL change)."""
        if not bio_dict:
            return
        self._fill_artist_page(bio_dict, image_path)

    def hide_popup(self):
        self._popup_url_loading = False
        if getattr(self, "_loading_overlay", None) and self._loading_overlay.isVisible():
            self._loading_overlay.hide()
        kb_ret = getattr(self, "_keyboard_refocus_widget", None)
        self._keyboard_refocus_widget = None
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.hide()

        def _restore_focus():
            if kb_ret is None:
                return
            try:
                from modules.keyboard_focus import force_keyboard_focus_ring

                if not kb_ret.isVisible() or not kb_ret.isEnabled():
                    return
                win = kb_ret.window()
                if win is not None and win.isVisible():
                    win.raise_()
                    win.activateWindow()
                kb_ret.setFocus(Qt.FocusReason.TabFocusReason)
                force_keyboard_focus_ring(kb_ret)
            except RuntimeError:
                pass

        QTimer.singleShot(0, _restore_focus)


# ============================================================================
# CUSTOM VOLUME SLIDER CLASS
# ============================================================================

class VolumeSlider(QWidget):
    """Custom vertical volume slider that fills from bottom up"""
    valueChanged = Signal(int)
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._minimum = 0
        self._maximum = 100
        self._is_dragging = False
        self._track_bg = None
        self._fill_color = None
        self.setFixedSize(20, 120)
        self.setMinimumSize(20, 120)
        self.setMaximumSize(20, 120)

    def set_theme_colors(self, track_bg=None, fill_color=None):
        """Set unfilled track and fill colors (from volume_popup_surface_colors)."""
        if track_bg == self._track_bg and fill_color == self._fill_color:
            return
        self._track_bg = track_bg
        self._fill_color = fill_color
        self.update()
    
    def setMinimum(self, value):
        self._minimum = value
    
    def setMaximum(self, value):
        self._maximum = value
    
    def setValue(self, value):
        if value != self._value:
            self._value = max(self._minimum, min(self._maximum, value))
            self.update()
            self.valueChanged.emit(self._value)
    
    def value(self):
        return self._value
    
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        # Use fixed width to prevent resizing (always accommodate 100%)
        width = 20  # Fixed width
        height = self.height()
        
        # Calculate fill height (from bottom up)
        fill_height = int((self._value - self._minimum) / (self._maximum - self._minimum) * height)
        p = _get_palette_from_widget(self)
        accent = p.get("accent", "#4a90e2")
        popup_bg = p.get("bg_main", "#2b2b2b")
        fill_color = self._fill_color or accent
        if self._track_bg:
            track_bg = self._track_bg
        else:
            text_hex = (p.get("text_primary") or "").strip() if p else ""
            track_bg = ensure_volume_slider_track_contrast(
                None, fill_color, popup_bg, text_hex=text_hex or None
            )
        # Draw background (unfilled area at top)
        painter.fillRect(0, 0, width, height - fill_height, QColor(track_bg))
        # Draw filled area (accent, from bottom)
        painter.fillRect(0, height - fill_height, width, fill_height, QColor(fill_color))
        
        # Handle is hidden - no circle drawn
    
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._is_dragging = True
            self._update_value_from_pos(event.position().y())
    
    def mouseMoveEvent(self, event):
        if self._is_dragging:
            self._update_value_from_pos(event.position().y())
    
    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._is_dragging = False
    
    def _update_value_from_pos(self, y):
        height = self.height()
        # Invert y: bottom is 0, top is height
        normalized = 1.0 - (y / height)
        normalized = max(0.0, min(1.0, normalized))
        value = int(self._minimum + normalized * (self._maximum - self._minimum))
        self.setValue(value)

# ============================================================================
# PLAYLIST SIDEBAR CLASS
# ============================================================================


class ClickableCoverArtLabel(QLabel):
    """QLabel for cover art display (no longer clickable - use image viewer button instead).
    Emits coverPainted once after each setPixmap when the widget has actually painted (so overlay
    can hide only after the cover is visible)."""
    coverPainted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending_paint_ack = False

    def setPixmap(self, pixmap):
        if pixmap is not None and not pixmap.isNull():
            self._pending_paint_ack = True
        super().setPixmap(pixmap)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._pending_paint_ack:
            self._pending_paint_ack = False
            self.coverPainted.emit()


def _gaussian_blur_pixmap(pixmap, radius=20, max_size=280, target_size=None):
    """Return a blurred copy of pixmap using NumPy/SciPy Gaussian blur when available; else fast scale-down/up. Scales to max_size for blur, then to target_size if given."""
    if not pixmap or pixmap.isNull():
        return QPixmap()
    img = pixmap.toImage()
    if img.format() != QImage.Format.Format_ARGB32 and img.format() != QImage.Format.Format_RGB32:
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    if w <= 0 or h <= 0:
        return pixmap.copy()
    # Downscale for cheaper blur
    if max(w, h) > max_size:
        scale = max_size / max(w, h)
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        img = img.scaled(nw, nh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        w, h = img.width(), img.height()
    sigma = max(1.0, min(radius / 2.0, min(w, h) / 8.0))
    try:
        import numpy as np
        from scipy.ndimage import gaussian_filter
        # QImage -> numpy without a per-pixel Python loop: read the raw ARGB32 buffer directly.
        # Format_ARGB32 is little-endian B,G,R,A per pixel; bytesPerLine() may be padded past w*4,
        # so reshape by stride then slice the real pixels. np.array(..) forces a writable, contiguous
        # copy (constBits() is read-only, so the per-channel blur below must not write into it).
        bpl = img.bytesPerLine()
        buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape((h, bpl))
        arr = np.array(buf[:, : w * 4], dtype=np.uint8).reshape((h, w, 4))
        # Blur each channel (sigma in pixels; same for x and y)
        for c in range(4):
            arr[:, :, c] = gaussian_filter(arr[:, :, c], sigma=sigma, mode="nearest")
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        # numpy back to QImage (buffer is BGRA for Format_ARGB32; .copy() so QImage owns its data)
        out = QImage(arr.data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        result = QPixmap.fromImage(out)
    except Exception as _e:
        # Fallback: cheap scale-down then scale-up (no freeze, lower quality)
        # In .exe this often means scipy/numpy not bundled or load failed; check launcher.spec hiddenimports + collect_dynamic_libs('scipy')
        logger.error(
            "Gaussian blur unavailable (using scale fallback for letterbox): %s",
            _e,
            exc_info=True,
        )
        small = pixmap.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        result = small.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    if target_size and (target_size.width() != w or target_size.height() != h):
        result = result.scaled(
            target_size.width(), target_size.height(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return result


class ZoomableImageViewer(QLabel):
    """QLabel with pan and zoom functionality for image viewer."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._cover_rect = None  # Rect where cover art is drawn (for viz overlay constraint)
        self._original_pixmap = None
        self._zoom_factor = 1.0
        self._base_zoom_factor = 1.0  # Initial zoom to fill frame
        self._pan_offset = QPoint(0, 0)
        self._last_pan_point = None
        self._is_panning = False
        self._min_zoom = 1.0  # Minimum zoom is the fill size (can't zoom out)
        self._max_zoom = 5.0  # Can zoom in to 500%
        self._zoom_level = 1  # Current zoom level (1-5)
        self._click_start_pos = None  # Track click position to distinguish click from drag
        self._drag_threshold = 5  # Pixels to move before considering click vs drag
        # Single reusable timer to delay panning activation (avoid creating a new QTimer on every mouse press)
        self._pan_delay_timer = QTimer(self)
        self._pan_delay_timer.setSingleShot(True)
        self._pan_delay_timer.timeout.connect(self._enable_panning)
        self._pan_delay_ms = 150  # Delay before enabling panning (ms)
        # When zoomed out: drag on cover art moves the window instead of panning (no pan when at min zoom)
        self._is_window_dragging = False
        self._window_drag_start_global = None
        self._dialog_pos_at_drag_start = None
        self._window_drag_chrome_notified = False
        self._on_window_drag_finished = None  # Optional callback when window-drag ends (e.g. persist position)
        self._iv_chrome_blur_controller = None  # IVChromeBlurController (set by image viewer setup)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMouseTracking(True)  # Track mouse for panning
        # Click / Tab / wheel can focus the canvas so arrow keys pan (only when this widget has focus, not controls/playlist).
        self.setFocusPolicy(Qt.FocusPolicy.WheelFocus)
        self._arrow_pan_px = 48  # pixels per arrow key (Shift = 3×)
        self._pending_fullscreen_toggle_after_release = False

    def _run_deferred_fullscreen_toggle(self):
        """Invoke IV fullscreen toggle after canvas mouse gesture has fully released."""
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is None:
            return
        try:
            if not dlg.isVisible():
                return
        except RuntimeError:
            return
        try:
            dlg._iv_fullscreen_from_canvas = True
        except Exception:
            pass
        toggle_fn = getattr(dlg, "_toggle_fullscreen", None)
        if not callable(toggle_fn):
            return
        try:
            toggle_fn()
        except Exception:
            pass

    def _maybe_run_pending_fullscreen_toggle_on_release(self, button):
        if not self._pending_fullscreen_toggle_after_release:
            return False
        if button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            return False
        self._pending_fullscreen_toggle_after_release = False
        QTimer.singleShot(0, self._run_deferred_fullscreen_toggle)
        return True

    def _is_viewer_fullscreen(self) -> bool:
        """True when IV is fullscreen (Qt WindowFullScreen or subprocess logical _fullscreen)."""
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is not None:
            try:
                if bool(dlg.windowState() & Qt.WindowState.WindowFullScreen):
                    return True
            except RuntimeError:
                pass
            if bool(getattr(dlg, "_fullscreen", False)):
                return True
        label_size = self.size()
        if label_size.width() <= 0 or label_size.height() <= 0:
            return False
        screen = getattr(self, "_screen_ref", None)
        if screen is None:
            try:
                from PySide6.QtGui import QGuiApplication

                screen = QGuiApplication.primaryScreen()
            except Exception:
                screen = None
        if screen is not None:
            try:
                screen_size = screen.geometry().size()
                width_match = abs(label_size.width() - screen_size.width()) < 20
                height_match = abs(label_size.height() - screen_size.height()) < 20
                if width_match and height_match:
                    return True
            except Exception:
                pass
        return False

    def _effective_label_size(self) -> QSize:
        """Label size for zoom math; prefer canvas surface when cover lags a resize."""
        label_size = self.size()
        dlg = getattr(self, "_dialog_ref", None)
        if dlg is not None and bool(getattr(dlg, "_fullscreen", False)):
            try:
                fw = int(dlg.width())
                fh = int(dlg.height())
            except Exception:
                fw, fh = 0, 0
            if fw > 0 and fh > 0 and (
                fw != label_size.width() or fh != label_size.height()
            ):
                return QSize(fw, fh)
        return label_size

    def setPixmap(self, pixmap):
        """Set the original pixmap and calculate initial fill zoom."""
        self._original_pixmap = pixmap
        # Calculate zoom factor to fill the current label size
        self._calculate_fill_zoom()
        self._zoom_factor = self._base_zoom_factor
        self._zoom_level = 1  # Reset to level 1 (fill)
        self._pan_offset = QPoint(0, 0)
        self._min_zoom = self._base_zoom_factor  # Can't zoom out below fill size
        self._update_display()
    
    def _calculate_fill_zoom(self):
        """Calculate zoom factor to fill the label while maintaining aspect ratio.
        In fullscreen mode: landscape uses 100% height, portrait uses 100% width."""
        if not self._original_pixmap or self._original_pixmap.isNull():
            self._base_zoom_factor = 1.0
            return
        
        label_size = self._effective_label_size()
        if label_size.width() <= 0 or label_size.height() <= 0:
            # If label not sized yet, use pixmap size as base
            self._base_zoom_factor = 1.0
            return
        
        pixmap_size = self._original_pixmap.size()
        
        # Calculate scale factors for both dimensions
        scale_x = label_size.width() / pixmap_size.width()
        scale_y = label_size.height() / pixmap_size.height()
        
        is_fullscreen = self._is_viewer_fullscreen()
        
        if is_fullscreen:
            # Fullscreen mode: fill height in landscape, fill width in portrait
            label_is_landscape = label_size.width() > label_size.height()
            if label_is_landscape:
                # Landscape: fill height (100% of height) - black bars on sides
                self._base_zoom_factor = scale_y
            else:
                # Portrait: fill width (100% of width) - black bars on top/bottom
                self._base_zoom_factor = scale_x
        else:
            # Normal mode: contain (best-fit) when _fit_contain (e.g. artist bio pic), else fill (cover)
            if getattr(self, "_fit_contain", False):
                self._base_zoom_factor = min(scale_x, scale_y)  # Fit inside, letterbox/pillarbox
            else:
                self._base_zoom_factor = max(scale_x, scale_y)  # Fill frame (cover)
    
    def _update_display(self):
        """Update the displayed pixmap based on current zoom and pan."""
        if not self._original_pixmap or self._original_pixmap.isNull():
            self._cover_rect = self.rect()
            super().setPixmap(QPixmap())
            return
        
        # Recalculate fill zoom if label size changed
        label_size = self._effective_label_size()
        if label_size.width() > 0 and label_size.height() > 0:
            old_base_zoom = self._base_zoom_factor
            self._calculate_fill_zoom()
            # Adjust current zoom proportionally if base zoom changed
            if old_base_zoom > 0 and self._base_zoom_factor != old_base_zoom:
                zoom_ratio = self._zoom_factor / old_base_zoom
                self._zoom_factor = self._base_zoom_factor * zoom_ratio
                self._min_zoom = self._base_zoom_factor
        
        # Ensure zoom is at least the minimum (fill size)
        if self._zoom_factor < self._min_zoom:
            self._zoom_factor = self._min_zoom
            self._pan_offset = QPoint(0, 0)  # Reset pan when at minimum zoom
        
        # Calculate scaled size
        scaled_size = QSize(
            int(self._original_pixmap.width() * self._zoom_factor),
            int(self._original_pixmap.height() * self._zoom_factor)
        )
        
        # Scale the pixmap
        scaled_pixmap = self._original_pixmap.scaled(
            scaled_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        
        # Create a pixmap the size of the label
        if label_size.width() <= 0 or label_size.height() <= 0:
            label_size = scaled_pixmap.size()
        
        # Check fullscreen early (needed for blurred letterbox option)
        is_fullscreen = self._is_viewer_fullscreen()
        
        display_pixmap = QPixmap(label_size)
        # Gaussian blur runs only in fullscreen (when letterbox is visible); not on first open or windowed mode
        use_blurred_letterbox = False
        if is_fullscreen and hasattr(self, '_dialog_ref') and self._dialog_ref:
            parent_win = getattr(self._dialog_ref, '_image_viewer_parent_window', None)
            if parent_win and getattr(parent_win, 'settings', None):
                use_blurred_letterbox = parent_win.settings.get('image_viewer_fullscreen_blurred_letterbox', True)
        if use_blurred_letterbox and self._original_pixmap and not self._original_pixmap.isNull():
            # Cache blurred background so zoom/pan don't recompute it (only when image or size changes)
            cache_key = (id(self._original_pixmap), label_size.width(), label_size.height())
            cached = getattr(self, '_blurred_letterbox_cache', None)
            cache_key_ok = getattr(self, '_blurred_letterbox_cache_key', None) == cache_key
            if cached and not cached.isNull() and cache_key_ok and cached.size() == label_size:
                display_pixmap = cached.copy()
            else:
                display_pixmap = _gaussian_blur_pixmap(
                    self._original_pixmap,
                    radius=24,
                    max_size=280,
                    target_size=label_size,
                )
                if display_pixmap.isNull():
                    display_pixmap = QPixmap(label_size)
                    display_pixmap.fill(Qt.GlobalColor.black)
                else:
                    self._blurred_letterbox_cache = display_pixmap.copy()
                    self._blurred_letterbox_cache_key = cache_key
        else:
            display_pixmap.fill(Qt.GlobalColor.black)
            # Free cache when not using blur
            if getattr(self, '_blurred_letterbox_cache_key', None) is not None:
                self._blurred_letterbox_cache = None
                self._blurred_letterbox_cache_key = None
        
        # Calculate position to draw scaled image (centered + pan offset)
        painter = QPainter(display_pixmap)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        
        # Calculate centered position
        center_x = (label_size.width() - scaled_pixmap.width()) // 2
        center_y = (label_size.height() - scaled_pixmap.height()) // 2
        
        # When leaving fullscreen, clear the one-time reset flag so next fullscreen entry starts centered
        _last_fs = getattr(self, '_image_viewer_was_fullscreen', False)
        if _last_fs and not is_fullscreen:
            self._fullscreen_pan_reset_done = False
        self._image_viewer_was_fullscreen = is_fullscreen
        
        # In fullscreen at minimum zoom: center the image (no panning at fill)
        if is_fullscreen and self._zoom_factor == self._min_zoom:
            self._pan_offset = QPoint(0, 0)
            x = center_x
            y = center_y
        else:
            # When entering fullscreen while zoomed, reset pan once so image starts centered
            if is_fullscreen and self._zoom_factor > self._min_zoom:
                if not getattr(self, '_fullscreen_pan_reset_done', False):
                    self._pan_offset = QPoint(0, 0)
                    self._fullscreen_pan_reset_done = True
            # Apply pan offset for normal panning (allows drag-to-pan when zoomed in fullscreen)
            x = center_x + self._pan_offset.x()
            y = center_y + self._pan_offset.y()
            
            # Constrain panning to keep image visible (no empty space beyond image edges)
            # Valid ranges: when image overfills (rw/rh <= 0): x in [rw, 0], y in [rh, 0]
            # When image has letterboxing (rw/rh > 0): x in [0, rw], y in [0, rh] so center stays valid
            rw = label_size.width() - scaled_pixmap.width()
            rh = label_size.height() - scaled_pixmap.height()
            if rw <= 0:
                x = max(rw, min(x, 0))
            else:
                x = max(0, min(x, rw))
            if rh <= 0:
                y = max(rh, min(y, 0))
            else:
                y = max(0, min(y, rh))
            
            # Update pan offset to constrained values
            self._pan_offset = QPoint(x - center_x, y - center_y)
        
        self._cover_rect = QRect(x, y, scaled_pixmap.width(), scaled_pixmap.height())
        painter.drawPixmap(x, y, scaled_pixmap)
        painter.end()
        
        super().setPixmap(display_pixmap)
    
    def get_cover_rect(self):
        """Return the rectangle (in widget coords) where the cover art is drawn. Used to constrain viz overlay to cover art area (e.g. in fullscreen with letterboxing)."""
        return getattr(self, '_cover_rect', None) or self.rect()

    def sample_source_rect_for_chrome_widget(self, chrome_widget):
        """Map chrome panel geometry to a source rect in _original_pixmap."""
        from modules.iv_chrome_backdrop import _panel_rect_on_image_label

        orig = getattr(self, "_original_pixmap", None)
        if orig is None or orig.isNull() or chrome_widget is None:
            return None
        panel = _panel_rect_on_image_label(chrome_widget, self)
        if panel.width() <= 0 or panel.height() <= 0:
            return None
        cover = self.get_cover_rect()
        if cover.width() <= 0 or cover.height() <= 0:
            cover = self.rect()
        intersect = panel.intersected(cover)
        zf = float(getattr(self, "_zoom_factor", 1.0) or 1.0)
        if zf <= 0:
            zf = 1.0
        ow, oh = orig.width(), orig.height()
        if intersect.isEmpty():
            fx = (panel.center().x() - cover.x()) / max(1.0, float(cover.width()))
            fy = (panel.center().y() - cover.y()) / max(1.0, float(cover.height()))
            fx = max(0.0, min(1.0, fx))
            fy = max(0.0, min(1.0, fy))
            src_w = max(1, int(panel.width() / zf))
            src_h = max(1, int(panel.height() / zf))
            src_x = max(0, min(int(fx * ow - src_w / 2), ow - src_w))
            src_y = max(0, min(int(fy * oh - src_h / 2), oh - src_h))
        else:
            src_x = int((intersect.x() - cover.x()) / zf)
            src_y = int((intersect.y() - cover.y()) / zf)
            src_w = max(1, int(intersect.width() / zf))
            src_h = max(1, int(intersect.height() / zf))
            src_x = max(0, min(src_x, ow - 1))
            src_y = max(0, min(src_y, oh - 1))
            src_w = max(1, min(src_w, ow - src_x))
            src_h = max(1, min(src_h, oh - src_y))
        return orig, src_x, src_y, src_w, src_h
    
    def _notify_iv_chrome_view_changed(self, *, interactive=None, window_moved=False):
        ctrl = getattr(self, "_iv_chrome_blur_controller", None)
        if ctrl is not None:
            try:
                ctrl.notify_view_changed(interactive=interactive, window_moved=window_moved)
            except Exception:
                pass

    def _apply_zoom_at_anchor(self, new_zoom: float, mouse_pos: QPoint):
        """Clamp zoom, reset pan at min zoom, adjust pan toward anchor (wheel and keyboard zoom)."""
        if not self._original_pixmap or self._original_pixmap.isNull():
            return
        old_zoom = self._zoom_factor
        self._zoom_factor = max(self._min_zoom, min(self._max_zoom, new_zoom))
        if self._zoom_factor == self._min_zoom:
            self._pan_offset = QPoint(0, 0)
        if self._zoom_factor == old_zoom:
            return
        label_center = QPoint(self.width() // 2, self.height() // 2)
        if self._is_dialog_fullscreen():
            mouse_offset = QPoint(0, 0)
        else:
            mouse_offset = mouse_pos - label_center
        zoom_ratio = self._zoom_factor / old_zoom
        self._pan_offset = QPoint(
            int((self._pan_offset.x() - mouse_offset.x()) * zoom_ratio + mouse_offset.x()),
            int((self._pan_offset.y() - mouse_offset.y()) * zoom_ratio + mouse_offset.y()),
        )
        self._update_display()
        self._notify_iv_chrome_view_changed()

    def wheelEvent(self, event):
        """Handle mouse wheel for zooming (only zoom in, not out below fill size)."""
        if not self._original_pixmap or self._original_pixmap.isNull():
            return
        mouse_pos = event.position().toPoint()
        zoom_delta = event.angleDelta().y() / 120.0  # Normalize to 1.0 per click
        zoom_speed = 0.1  # 10% per scroll step
        new_zoom = self._zoom_factor * (1.0 + zoom_delta * zoom_speed)
        self._apply_zoom_at_anchor(new_zoom, mouse_pos)
        if self._is_zoomed_in():
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def keyPressEvent(self, event):
        """Esc: same as app-level image viewer handler. Arrows pan when zoomed in and this canvas has focus."""
        if event.key() == Qt.Key.Key_Escape:
            dlg = getattr(self, "_dialog_ref", None)
            win = getattr(dlg, "_image_viewer_parent_window", None) if dlg is not None else None
            if win is not None and hasattr(win, "_image_viewer_handle_escape_keypress"):
                if win._image_viewer_handle_escape_keypress():
                    event.accept()
                    return
            super().keyPressEvent(event)
            return
        if not self._is_zoomed_in():
            super().keyPressEvent(event)
            return
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            super().keyPressEvent(event)
            return
        k = event.key()
        if k not in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            super().keyPressEvent(event)
            return
        step = self._arrow_pan_px
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            step *= 3
        if k == Qt.Key.Key_Left:
            delta = QPoint(step, 0)
        elif k == Qt.Key.Key_Right:
            delta = QPoint(-step, 0)
        elif k == Qt.Key.Key_Up:
            delta = QPoint(0, step)
        else:
            delta = QPoint(0, -step)
        self._pan_offset += delta
        self._update_display()
        self._notify_iv_chrome_view_changed(interactive=True)
        event.accept()

    def _zoom_keyboard_step(self, direction: int):
        """One Ctrl+/Ctrl- style step (+1 zoom in, -1 out); same factor as one wheel detent."""
        if not self._original_pixmap or self._original_pixmap.isNull():
            return
        zoom_speed = 0.1
        new_zoom = self._zoom_factor * (1.0 + float(direction) * zoom_speed)
        center = QPoint(self.width() // 2, self.height() // 2)
        self._apply_zoom_at_anchor(new_zoom, center)
    
    def _is_zoomed_in(self):
        """True if zoomed in (can pan image); False if at fill/zoomed out (drag moves window)."""
        return self._original_pixmap is not None and not self._original_pixmap.isNull() and self._zoom_factor > self._min_zoom

    def _is_dialog_fullscreen(self):
        """True if the image viewer dialog is in fullscreen (window-drag on cover is disabled)."""
        return self._is_viewer_fullscreen()

    def reset_view_or_toggle_fullscreen(self):
        """Middle- or double-click: reset zoom when zoomed in; else toggle fullscreen after mouse release."""
        if self._is_zoomed_in():
            self.reset_view()
            return
        self._pending_fullscreen_toggle_after_release = True

    def mousePressEvent(self, event):
        """Handle mouse press: when zoomed out, prepare for window-drag; when zoomed in, prepare for pan."""
        if event.button() == Qt.MouseButton.MiddleButton:
            self.reset_view_or_toggle_fullscreen()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._click_start_pos = event.position().toPoint()
            self._last_pan_point = event.position().toPoint()
            # Cancel any existing pan delay timer
            if self._pan_delay_timer:
                self._pan_delay_timer.stop()

            if self._is_zoomed_in():
                # Zoomed in: enable panning after delay (current behavior)
                self._is_panning = False
                self._is_window_dragging = False
                self._pan_delay_timer.start(self._pan_delay_ms)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
            else:
                # Zoomed out: prepare for window-drag only if not fullscreen (no panning)
                self._is_panning = False
                self._is_window_dragging = False
                self._window_drag_chrome_notified = False
                dialog_ref = getattr(self, "_dialog_ref", None)
                if (
                    not self._is_dialog_fullscreen()
                    and dialog_ref is not None
                    and not getattr(dialog_ref, "_iv_canvas_offload_active", False)
                ):
                    self._window_drag_start_global = event.globalPosition().toPoint()
                    self._dialog_pos_at_drag_start = dialog_ref.pos()
                else:
                    self._window_drag_start_global = None
                    self._dialog_pos_at_drag_start = None
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event):
        """Double-click: same as middle-click — reset zoom when zoomed in, else toggle fullscreen."""
        try:
            if event.button() == Qt.MouseButton.LeftButton:
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self._is_panning = False
                self._click_start_pos = None
                self._last_pan_point = None
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.reset_view_or_toggle_fullscreen()
                event.accept()
                return
        except Exception:
            pass
        try:
            super().mouseDoubleClickEvent(event)
        except Exception:
            pass
    
    def _enable_panning(self):
        """Enable panning after delay - only if mouse is still pressed and has moved."""
        if self._click_start_pos is not None and self._last_pan_point is not None:
            # Check if mouse moved enough to be considered a drag
            current_pos = self.mapFromGlobal(QCursor.pos())
            move_distance = (current_pos - self._click_start_pos).manhattanLength()
            if move_distance > self._drag_threshold:
                self._is_panning = True
                self._last_pan_point = current_pos
                self._notify_iv_chrome_view_changed(interactive=True)
    
    def mouseMoveEvent(self, event):
        """Handle mouse move: when zoomed out drag moves window; when zoomed in drag pans image."""
        current_global = event.globalPosition().toPoint()
        current_pos = event.position().toPoint()

        # Zoomed out: window-drag (after threshold), disabled in fullscreen
        dialog_ref = getattr(self, "_dialog_ref", None)
        if dialog_ref is not None and getattr(dialog_ref, "_iv_canvas_offload_active", False):
            self._is_window_dragging = False
            self._window_drag_start_global = None
            self._dialog_pos_at_drag_start = None
            self._window_drag_chrome_notified = False
        elif (not self._is_zoomed_in() and not self._is_dialog_fullscreen()
                and self._window_drag_start_global is not None and dialog_ref is not None):
            move_distance = (current_global - self._window_drag_start_global).manhattanLength()
            started = getattr(self, "_on_window_drag_started", None)
            # IV canvas subprocess: hide main-process chrome after 1px so UI does not lag behind fast drags.
            hide_threshold = 1 if callable(started) else (self._drag_threshold + 1)
            if (
                not self._window_drag_chrome_notified
                and move_distance >= hide_threshold
                and callable(started)
            ):
                started()
                self._window_drag_chrome_notified = True
            if not self._is_window_dragging and move_distance > self._drag_threshold:
                self._is_window_dragging = True
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self.setCursor(Qt.CursorShape.SizeAllCursor)
            if self._is_window_dragging and self._dialog_pos_at_drag_start is not None:
                delta = current_global - self._window_drag_start_global
                dialog_ref.move(
                    self._dialog_pos_at_drag_start.x() + delta.x(),
                    self._dialog_pos_at_drag_start.y() + delta.y()
                )
            return

        # Zoomed in: panning (existing behavior)
        if self._click_start_pos is not None:
            move_distance = (current_pos - self._click_start_pos).manhattanLength()
            if move_distance > self._drag_threshold * 2:
                if self._pan_delay_timer:
                    self._pan_delay_timer.stop()
                self._is_panning = True

        if self._is_panning and self._last_pan_point:
            delta = current_pos - self._last_pan_point
            self._pan_offset += delta
            self._last_pan_point = current_pos
            self._update_display()
            self._notify_iv_chrome_view_changed(interactive=True)
    
    def mouseReleaseEvent(self, event):
        """Handle mouse release: stop panning or window-drag; run deferred fullscreen toggle if armed."""
        if event.button() == Qt.MouseButton.LeftButton:
            self._maybe_run_pending_fullscreen_toggle_on_release(event.button())
            was_window_dragging = self._is_window_dragging
            chrome_hide_notified = bool(getattr(self, "_window_drag_chrome_notified", False))
            if self._pan_delay_timer:
                self._pan_delay_timer.stop()
            self._is_panning = False
            self._is_window_dragging = False
            self._window_drag_start_global = None
            self._dialog_pos_at_drag_start = None
            self._last_pan_point = None
            self._click_start_pos = None
            self._window_drag_chrome_notified = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if (was_window_dragging or chrome_hide_notified) and callable(
                getattr(self, "_on_window_drag_finished", None)
            ):
                self._on_window_drag_finished()
            self._notify_iv_chrome_view_changed(window_moved=was_window_dragging)
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            if self._maybe_run_pending_fullscreen_toggle_on_release(event.button()):
                event.accept()
                return
        try:
            super().mouseReleaseEvent(event)
        except Exception:
            pass
    
    def resizeEvent(self, event):
        """Handle resize to update display."""
        super().resizeEvent(event)
        ctrl = getattr(self, "_iv_chrome_blur_controller", None)
        if ctrl is not None:
            try:
                ctrl.on_panel_geometry_changed()
            except Exception:
                pass
        self._update_display()
    
    def reset_view(self):
        """Reset zoom and pan to default (fill frame)."""
        self._zoom_level = 1
        self._zoom_factor = self._base_zoom_factor
        self._pan_offset = QPoint(0, 0)
        self._update_display()
        self._notify_iv_chrome_view_changed(interactive=False)

class TrackChangeNotification(QWidget):
    """Floating notification widget that appears on track changes."""
    
    def __init__(self, parent_window, parent=None):
        super().__init__(parent)
        self.parent_window = parent_window
        self._dismiss_timer = None
        self._fade_animation = None
        self._fade_on_finished = None
        self._current_url = None
        self._notification_title_color = "#e0e0e0"  # theme text_primary; used by custom paint
        
        # Setup UI
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(400, 100)  # Larger size for better readability
        
        # Main container (store for theme refresh)
        container = QFrame(self)
        self._notification_container = container
        container.setObjectName("notificationContainer")
        container.setStyleSheet("""
            QFrame#notificationContainer {
                background-color: #2b2b2b;
                border: 1px solid #444;
                border-radius: 8px;
            }
        """)
        
        layout = QHBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(15)
        
        # Cover art (larger for better visibility)
        self.cover_art_label = QLabel(container)
        self.cover_art_label.setFixedSize(75, 75)
        self.cover_art_label.setScaledContents(True)
        self.cover_art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_art_label.setStyleSheet("""
            QLabel {
                background-color: #1a1a1a;
                border-radius: 4px;
            }
        """)
        layout.addWidget(self.cover_art_label)
        
        # Text info
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(6)
        
        self.track_title_label = QLabel(container)
        self.track_title_label.setStyleSheet("""
            QLabel {
                color: #ffffff;
                font-weight: bold;
                font-size: 15px;
            }
        """)
        self.track_title_label.setText("Track Title")
        # Set size policy to allow label to expand and use available width (up to 196px)
        self.track_title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Create a custom paint event that clips text cleanly to prevent overlap with buttons
        def paint_track_title_with_clipping(event):
            painter = QPainter(self.track_title_label)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            # Clip to label rectangle to hide overflow cleanly
            painter.setClipRect(self.track_title_label.rect())
            # Calculate actual available width for text: notification width - margins - cover art - spacing - button container
            # This ensures text doesn't overlap the 90px button container at top-right
            notification_width = 400
            container_left_margin = 12
            cover_art_width = 75
            spacing = 15
            container_right_margin = 12
            button_container_width = 90
            # Maximum available width for text area (196px)
            max_text_width = notification_width - container_left_margin - cover_art_width - spacing - container_right_margin - button_container_width
            # Always use the full available width (196px) for text, regardless of label width
            # This ensures we use maximum space and only truncate when text actually exceeds 196px
            label_width = self.track_title_label.rect().width()
            text_rect_width = max_text_width  # Use full 196px available width
            # Adjust text rect to use calculated width (clamp to label width if label is smaller)
            if label_width < text_rect_width:
                text_rect_width = label_width
            text_rect = self.track_title_label.rect().adjusted(0, 0, -(label_width - text_rect_width), 0)
            text = self.track_title_label.text()
            font = self.track_title_label.font()
            font.setPixelSize(15)  # Match label font size
            painter.setFont(font)
            title_color = getattr(self, "_notification_title_color", "#e0e0e0")
            painter.setPen(QColor(title_color))
            font_metrics = QFontMetrics(font)
            text_width = font_metrics.horizontalAdvance(text)
            # If text fits, draw it normally; otherwise elide on right
            if text_width <= text_rect.width():
                # Text fits - draw normally
                painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            else:
                # Text too long - elide on right
                elided_text = font_metrics.elidedText(text, Qt.TextElideMode.ElideRight, text_rect.width())
                painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_text)
        self.track_title_label.paintEvent = paint_track_title_with_clipping
        text_layout.addWidget(self.track_title_label)
        
        self.album_label = QLabel(container)
        self.album_label.setStyleSheet("""
            QLabel {
                color: #d0d0d0;
                font-size: 13px;
            }
        """)
        self.album_label.setText("Album")
        text_layout.addWidget(self.album_label)
        
        self.artist_label = QLabel(container)
        self.artist_label.setStyleSheet("""
            QLabel {
                color: #b0b0b0;
                font-size: 12px;
            }
        """)
        self.artist_label.setText("Artist")
        text_layout.addWidget(self.artist_label)
        
        layout.addLayout(text_layout)
        layout.addStretch()
        
        # Main container layout
        container_layout = QVBoxLayout(self)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.addWidget(container)
        
        # Button container (top-right overlay - positioned absolutely)
        self.button_container = QWidget(container)
        self.button_container.setFixedSize(90, 32)
        self.button_container.setStyleSheet("background-color: transparent;")
        button_layout = QHBoxLayout(self.button_container)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(4)
        
        # Browser button
        self.browser_btn = QPushButton(self.button_container)
        self.browser_btn.setFixedSize(26, 26)
        self.browser_btn.setToolTip("Open album in browser")
        self.browser_btn.setStyleSheet("""
            QPushButton {
                background-color: #3a3a3a;
                border: none;
                border-radius: 4px;
                color: #ffffff;
            }
            QPushButton:hover {
                background-color: #4a4a4a;
            }
        """)
        # Use QtAwesome icon with fallback (same pattern as other buttons)
        if HAS_QT_AWESOME:
            # Try with explicit fa5 prefix first, then let get_icon handle fallback
            icon = get_icon('fa5.external-link-alt', color='#ffffff')
            if not icon:
                # Fallback: try without prefix to let get_icon add it
                icon = get_icon('external-link-alt', color='#ffffff')
            if icon:
                self.browser_btn.setIcon(icon)
                self.browser_btn.setIconSize(QSize(18, 18))
                self.browser_btn.setText("")  # Clear text when icon is set
            else:
                self.browser_btn.setText("🌐")
        else:
            self.browser_btn.setText("🌐")
        self.browser_btn.clicked.connect(self._on_browser_clicked)
        button_layout.addWidget(self.browser_btn)
        
        # Settings button
        self.settings_btn = QPushButton(self.button_container)
        self.settings_btn.setFixedSize(26, 26)
        self.settings_btn.setToolTip("Notification settings")
        self.settings_btn.setStyleSheet("""
            QPushButton {
                background-color: #3a3a3a;
                border: none;
                border-radius: 4px;
                color: #ffffff;
            }
            QPushButton:hover {
                background-color: #4a4a4a;
            }
        """)
        # Use QtAwesome icon with fallback (same pattern as other buttons)
        if HAS_QT_AWESOME:
            # Try with explicit fa5 prefix first, then let get_icon handle fallback
            icon = get_icon('fa5.cog', color='#ffffff')
            if not icon:
                # Fallback: try without prefix to let get_icon add it
                icon = get_icon('cog', color='#ffffff')
            if icon:
                self.settings_btn.setIcon(icon)
                self.settings_btn.setIconSize(QSize(18, 18))
                self.settings_btn.setText("")  # Clear text when icon is set
            else:
                self.settings_btn.setText("⚙")
        else:
            self.settings_btn.setText("⚙")
        self.settings_btn.clicked.connect(self._on_settings_clicked)
        button_layout.addWidget(self.settings_btn)
        
        # Close button
        self.close_btn = QPushButton(self.button_container)
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setToolTip("Close")
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: #3a3a3a;
                border: none;
                border-radius: 4px;
                color: #ffffff;
            }
            QPushButton:hover {
                background-color: #ff4444;
            }
        """)
        # Use QtAwesome icon with fallback (same pattern as other buttons)
        if HAS_QT_AWESOME:
            # Try with explicit fa5 prefix first, then let get_icon handle fallback
            icon = get_icon('fa5.times', color='#ffffff')
            if not icon:
                # Fallback: try without prefix to let get_icon add it
                icon = get_icon('times', color='#ffffff')
            if icon:
                self.close_btn.setIcon(icon)
                self.close_btn.setIconSize(QSize(18, 18))
                self.close_btn.setText("")  # Clear text when icon is set
            else:
                self.close_btn.setText("×")
        else:
            self.close_btn.setText("×")
        self.close_btn.clicked.connect(self.dismiss)
        self.close_btn.installEventFilter(self)  # so we can set white icon on hover
        button_layout.addWidget(self.close_btn)
        
        # Position button container at top-right (will be updated in show_notification)
        self.button_container.setParent(container)
        self.button_container.raise_()
        
        # Make container clickable to bring window to focus
        container.mousePressEvent = self._on_container_clicked
        
        # Setup fade animation
        self._fade_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fade_effect)
        self._fade_effect.setOpacity(0.0)
        self._notification_cover_cache = {}  # norm page URL -> 75×75 pixmap
        
        # Initially hidden
        self.hide()
        
        self._apply_notification_theme_styles()
    
    def _apply_notification_theme_styles(self):
        """Apply current theme palette to track change notification (container, labels, buttons)."""
        try:
            p = None
            if self.parent_window and hasattr(self.parent_window, "get_palette"):
                p = self.parent_window.get_palette()
            if not p:
                return
            bg_main = p.get("bg_main", "#2b2b2b")
            bg_raised = p.get("bg_raised", "#1a1a1a")
            bg_hover = p.get("bg_hover", "#3a3a3a")
            bg_pressed = p.get("bg_pressed", "#4a4a4a")
            text_primary = p.get("text_primary", "#e0e0e0")
            text_secondary = p.get("text_secondary", "#b0b0b0")
            icon_color = p.get("icon_default", text_primary)
            # Match nano frame + regular panel hairline from bg_main (not palette.border + contrasting pin)
            border = _themed_panel_outline(bg_main)
            # Button face: pale grey shells use #e8e8e8; bright album colors (e.g. yellow) stay on-palette.
            is_light = _hex_luminance(bg_main) > 0.5
            if is_light:
                if _hex_luminance(bg_main) >= 0.62:
                    if abs(_hex_luminance(text_primary) - _hex_luminance(bg_main)) >= 0.12:
                        bg_btn = _mix_hex_linear(bg_main, text_primary, 0.14)
                        bg_btn_hover = _mix_hex_linear(bg_main, text_primary, 0.22)
                    else:
                        bg_btn = _darken_hex(bg_main, 0.12)
                        bg_btn_hover = _darken_hex(bg_main, 0.18)
                else:
                    bg_btn = "#e8e8e8"
                    bg_btn_hover = "#d0d0d0"
            else:
                bg_btn = _lighten_hex(bg_main, 0.12)
                bg_btn_hover = _lighten_hex(bg_main, 0.18)
            
            self._notification_title_color = text_primary
            self._notification_icon_color = icon_color  # for close button restore after hover
            # Skip expensive QSS reparsing/polish when nothing changed.
            style_stats = {"applied": 0, "skipped": 0}
            def _set_style_if_changed(widget, ss):
                if not widget or not hasattr(widget, "setStyleSheet"):
                    return
                try:
                    if hasattr(widget, "styleSheet") and widget.styleSheet() == ss:
                        style_stats["skipped"] += 1
                        return
                except Exception:
                    pass
                try:
                    widget.setStyleSheet(ss)
                    style_stats["applied"] += 1
                except RuntimeError:
                    pass
            
            if getattr(self, "_notification_container", None):
                _set_style_if_changed(self._notification_container, f"""
                QFrame#notificationContainer {{
                    background-color: {bg_main};
                    border: 1px solid {border};
                    border-radius: 8px;
                }}
            """)
            if getattr(self, "cover_art_label", None):
                _set_style_if_changed(self.cover_art_label, f"""
                QLabel {{
                    background-color: {bg_raised};
                    border-radius: 4px;
                }}
            """)
            if getattr(self, "track_title_label", None):
                _set_style_if_changed(self.track_title_label, f"""
                QLabel {{
                    color: {text_primary};
                    font-weight: bold;
                    font-size: 15px;
                }}
            """)
            # Album and artist use primary text color (same as track title) so they match the theme
            if getattr(self, "album_label", None):
                _set_style_if_changed(self.album_label, f"""
                QLabel {{
                    color: {text_primary};
                    font-size: 13px;
                }}
            """)
            if getattr(self, "artist_label", None):
                _set_style_if_changed(self.artist_label, f"""
                QLabel {{
                    color: {text_primary};
                    font-size: 12px;
                }}
            """)
            btn_style = f"""
            QPushButton {{
                background-color: {bg_btn};
                border: none;
                border-radius: 4px;
                color: {icon_color};
            }}
            QPushButton:hover {{
                background-color: {bg_btn_hover};
            }}
        """
            if getattr(self, "browser_btn", None):
                _set_style_if_changed(self.browser_btn, btn_style)
                if HAS_QT_AWESOME:
                    icon = get_icon("fa5.external-link-alt", color=icon_color) or get_icon("external-link-alt", color=icon_color)
                    if icon:
                        self.browser_btn.setIcon(icon)
                        self.browser_btn.setIconSize(QSize(18, 18))
            if getattr(self, "settings_btn", None):
                _set_style_if_changed(self.settings_btn, btn_style)
                if HAS_QT_AWESOME:
                    icon = get_icon("fa5.cog", color=icon_color) or get_icon("cog", color=icon_color)
                    if icon:
                        self.settings_btn.setIcon(icon)
                        self.settings_btn.setIconSize(QSize(18, 18))
            if getattr(self, "close_btn", None):
                close_style = f"""
                QPushButton {{
                    background-color: {bg_btn};
                    border: none;
                    border-radius: 4px;
                    color: {icon_color};
                }}
                QPushButton:hover {{
                    background-color: #ff4444;
                    color: #ffffff;
                }}
            """
                _set_style_if_changed(self.close_btn, close_style)
                if HAS_QT_AWESOME:
                    icon = get_icon("fa5.times", color=icon_color) or get_icon("times", color=icon_color)
                    if icon:
                        self.close_btn.setIcon(icon)
                        self.close_btn.setIconSize(QSize(18, 18))
            logger.debug(f"[Theme perf] notification styles applied={style_stats['applied']} skipped={style_stats['skipped']}")
        except RuntimeError:
            # Widget or child was deleted (e.g. after switching nano/regular mode); ignore
            pass
    
    def apply_theme_styles(self):
        """Public method for player_window to refresh notification theme."""
        self._apply_notification_theme_styles()
    
    def eventFilter(self, obj, event):
        """Close button: show white icon on hover so it contrasts with red background."""
        if obj is getattr(self, "close_btn", None) and HAS_QT_AWESOME:
            if event.type() == QEvent.Type.Enter:
                icon = get_icon("fa5.times", color="#ffffff") or get_icon("times", color="#ffffff")
                if icon:
                    self.close_btn.setIcon(icon)
                    self.close_btn.setIconSize(QSize(18, 18))
            elif event.type() == QEvent.Type.Leave:
                icon_color = getattr(self, "_notification_icon_color", "#e0e0e0")
                icon = get_icon("fa5.times", color=icon_color) or get_icon("times", color=icon_color)
                if icon:
                    self.close_btn.setIcon(icon)
                    self.close_btn.setIconSize(QSize(18, 18))
        return super().eventFilter(obj, event)
    
    def showEvent(self, event):
        """Update button position when notification is shown."""
        super().showEvent(event)
        QTimer.singleShot(0, self._update_button_position)
    
    def resizeEvent(self, event):
        """Update button position when notification is resized."""
        super().resizeEvent(event)
        self._update_button_position()
    
    def _on_container_clicked(self, event):
        """Bring parent window to focus when notification is clicked."""
        if self.parent_window:
            try:
                if hasattr(self.parent_window, "_focus_active_mode_window_from_notification"):
                    self.parent_window._focus_active_mode_window_from_notification()
                    return
                if hasattr(self.parent_window, 'show'):
                    self.parent_window.show()
                if hasattr(self.parent_window, 'raise_'):
                    self.parent_window.raise_()
                if hasattr(self.parent_window, 'activateWindow'):
                    self.parent_window.activateWindow()
            except (RuntimeError, AttributeError):
                pass
    
    def _on_browser_clicked(self):
        """Open current album URL in browser."""
        if self._current_url:
            try:
                QDesktopServices.openUrl(QUrl(self._current_url))
            except Exception:
                pass
    
    def _on_settings_clicked(self):
        """Open notification settings dialog."""
        if self.parent_window:
            try:
                if hasattr(self.parent_window, '_show_notification_settings'):
                    self.parent_window._show_notification_settings()
            except (RuntimeError, AttributeError):
                pass
    
    def show_notification(self, track_title, album, artist, cover_art_path, current_url):
        """Show notification with track information."""
        if not self.parent_window:
            return
        
        # Check if notifications are enabled
        settings = getattr(self.parent_window, 'settings', {})
        if not settings.get('track_notification_enabled', True):
            return
        
        # Apply current theme so each new content (replacement or first) uses latest palette (e.g. after URL/album change)
        try:
            self._apply_notification_theme_styles()
        except RuntimeError:
            return  # Widget or child was deleted (e.g. after switching nano/regular mode)
        
        prev_page_norm = self._norm_page_url(getattr(self, "_current_url", None))
        page_norm = self._norm_page_url(current_url)
        same_album = bool(prev_page_norm and page_norm and prev_page_norm == page_norm)

        self._current_url = current_url
        
        # Update text
        self.track_title_label.setText(track_title or "Unknown Track")
        self.album_label.setText(album or "Unknown Album")
        self.artist_label.setText(artist or "Unknown Artist")
        
        self._apply_notification_cover(current_url, cover_art_path, same_album=same_album)
        
        # Position notification and buttons
        self._update_position()
        self._update_button_position()
        
        # Cancel any existing timer and in-flight dismiss fade
        if self._dismiss_timer:
            self._dismiss_timer.stop()
        
        replacing_visible = self.isVisible() and self._opacity() > 0.05
        
        # Setup auto-dismiss timer
        duration = settings.get('track_notification_duration', 5) * 1000
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.dismiss)
        self._dismiss_timer.start(duration)
        
        # Fade in (or hold/re-brighten when replacing a still-visible toast)
        self._fade_in(replace=replacing_visible)

    def _norm_page_url(self, url) -> str:
        u = (url or "").strip().rstrip("/").split("?")[0].split("#")[0] or ""
        if u.startswith("http://"):
            u = "https://" + u[len("http://"):]
        return u.lower()

    def _set_cover_pixmap(self, pixmap, page_url=None) -> None:
        if pixmap is None or pixmap.isNull():
            return
        self.cover_art_label.setPixmap(pixmap)
        if page_url:
            norm = self._norm_page_url(page_url)
            if norm:
                self._notification_cover_cache[norm] = pixmap

    def _apply_notification_cover(self, page_url, cover_art_path_hint=None, *, same_album=False) -> None:
        """Resolve cover synchronously when possible; defer to network only as last resort."""
        page_norm = self._norm_page_url(page_url)
        cached = self._notification_cover_cache.get(page_norm) if page_norm else None
        if cached is not None and not cached.isNull():
            self.cover_art_label.setPixmap(cached)
            return

        pw = self.parent_window
        scaled = None
        async_url = None
        if pw and hasattr(pw, "resolve_notification_cover"):
            try:
                scaled, async_url = pw.resolve_notification_cover(page_url, cover_art_path_hint)
            except Exception:
                scaled, async_url = None, None

        if scaled is not None and not scaled.isNull():
            self._set_cover_pixmap(scaled, page_url)
            return

        if async_url:
            if not same_album:
                existing = self.cover_art_label.pixmap()
                if existing is None or existing.isNull():
                    self.cover_art_label.clear()
            self._load_cover_art_from_url(async_url, page_url, image_url=async_url)
            return

        if cover_art_path_hint and Path(cover_art_path_hint).is_file():
            disk = QPixmap(cover_art_path_hint)
            if not disk.isNull():
                scaled = disk.scaled(
                    75,
                    75,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._set_cover_pixmap(scaled, page_url)
                return

        if same_album:
            existing = self.cover_art_label.pixmap()
            if existing is not None and not existing.isNull():
                return

        self.cover_art_label.clear()

    def refresh_cover_art_for_current_url(self) -> None:
        """Re-resolve cover when main-window art lands after the toast is already visible."""
        if not self.isVisible() or not self._current_url:
            return
        self._apply_notification_cover(self._current_url, cover_art_path_hint=None, same_album=True)
    
    def _load_cover_art_from_url(self, url, current_url_for_validation=None, *, image_url=None):
        """Load cover art from URL asynchronously. If current_url_for_validation is set, only apply the loaded image when the notification is still showing that URL (avoids wrong art after URL switch)."""
        if not url:
            return

        fetch_url = image_url or url
        pw = self.parent_window
        if pw and hasattr(pw, "_cover_art_cache_pixmap_for_url"):
            try:
                cached = pw._cover_art_cache_pixmap_for_url(fetch_url)
                if cached is not None and not cached.isNull():
                    scaled = cached.scaled(
                        75,
                        75,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self._set_cover_pixmap(scaled, current_url_for_validation)
                    return
            except Exception:
                pass
        if pw and hasattr(pw, "_make_bandcamp_network_request"):
            request = pw._make_bandcamp_network_request(fetch_url)
        else:
            request = QNetworkRequest(QUrl(fetch_url))
        if not hasattr(self, '_notification_network_manager'):
            self._notification_network_manager = QNetworkAccessManager(self)
        reply = self._notification_network_manager.get(request)
        reply.setProperty("image_url", fetch_url)
        reply.finished.connect(
            lambda: self._on_cover_art_loaded(reply, current_url_for_validation, fetch_url)
        )
    
    def _on_cover_art_loaded(self, reply, current_url_for_validation=None, image_url=None):
        """Handle cover art download completion. Only set pixmap if notification is still for the same URL (avoids overwriting with previous album art after URL switch)."""
        try:
            if current_url_for_validation is not None:
                cur = self._norm_page_url(getattr(self, '_current_url', None))
                val = self._norm_page_url(current_url_for_validation)
                if cur != val:
                    return  # User switched URL; don't apply this (stale) art
            if reply.error() == QNetworkReply.NetworkError.NoError:
                data = reply.readAll()
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    fetch_url = image_url or reply.property("image_url") or reply.url().toString()
                    pw = self.parent_window
                    if pw and fetch_url:
                        cache = getattr(pw, "_cover_art_cache", None)
                        if cache is not None:
                            cache[fetch_url] = pixmap
                    scaled = pixmap.scaled(
                        75,
                        75,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self._set_cover_pixmap(scaled, current_url_for_validation)
        except Exception:
            pass
        finally:
            reply.deleteLater()
    
    def _update_position(self):
        """Update notification position based on settings (relative to screen, not window)."""
        if not self.parent_window:
            return
        
        settings = getattr(self.parent_window, 'settings', {})
        position = settings.get('track_notification_position', 'bottom-right')
        screen_index = settings.get('track_notification_screen', 0)
        
        try:
            # Get screen by user preference (which monitor to display on)
            screens = QApplication.screens()
            if screens and 0 <= screen_index < len(screens):
                screen = screens[screen_index]
            else:
                screen = QApplication.primaryScreen()
            if not screen:
                screen = QApplication.primaryScreen()
            
            screen_geom = screen.availableGeometry()
            
            margin = 20
            notification_width = self.width()
            notification_height = self.height()
            
            if position == 'top-right':
                x = screen_geom.x() + screen_geom.width() - notification_width - margin
                y = screen_geom.y() + margin
            elif position == 'top-center':
                x = screen_geom.x() + (screen_geom.width() - notification_width) // 2
                y = screen_geom.y() + margin
            elif position == 'top-left':
                x = screen_geom.x() + margin
                y = screen_geom.y() + margin
            elif position == 'bottom-left':
                x = screen_geom.x() + margin
                y = screen_geom.y() + screen_geom.height() - notification_height - margin
            elif position == 'bottom-center':
                x = screen_geom.x() + (screen_geom.width() - notification_width) // 2
                y = screen_geom.y() + screen_geom.height() - notification_height - margin
            elif position == 'center':
                x = screen_geom.x() + (screen_geom.width() - notification_width) // 2
                y = screen_geom.y() + (screen_geom.height() - notification_height) // 2
            else:  # bottom-right (default)
                x = screen_geom.x() + screen_geom.width() - notification_width - margin
                y = screen_geom.y() + screen_geom.height() - notification_height - margin
            
            self.move(x, y)
        except (RuntimeError, AttributeError):
            pass

    def restart_dismiss_timer_if_visible(self):
        """If the notification is visible, restart the auto-dismiss timer using current settings (e.g. after duration preview)."""
        if not self.isVisible() or not self.parent_window:
            return
        if self._dismiss_timer:
            self._dismiss_timer.stop()
        settings = getattr(self.parent_window, 'settings', {})
        duration_ms = settings.get('track_notification_duration', 5) * 1000
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.dismiss)
        self._dismiss_timer.start(duration_ms)
    
    def _update_button_position(self):
        """Update button container position to top-right of notification."""
        if not hasattr(self, 'button_container') or not self.button_container:
            return
        
        try:
            container = self.button_container.parent()
            if not container:
                return
            
            container_width = container.width()
            button_width = self.button_container.width()
            margin = 5
            
            # Position at top-right
            x = container_width - button_width - margin
            y = margin
            
            self.button_container.move(x, y)
            self.button_container.raise_()
        except (RuntimeError, AttributeError):
            pass
    
    def _opacity(self) -> float:
        """Current fade effect opacity (0.0–1.0)."""
        try:
            return float(self._fade_effect.opacity())
        except Exception:
            return 0.0

    def _fade_enabled(self) -> bool:
        """Whether show/dismiss should animate opacity (Settings > Notifications)."""
        settings = getattr(self.parent_window, "settings", {}) if self.parent_window else {}
        return bool(settings.get("track_notification_fade", True))

    def _stop_fade_animation(self) -> None:
        """Stop any in-flight fade and disconnect completion handlers."""
        anim = self._fade_animation
        if not anim:
            return
        try:
            anim.stop()
        except Exception:
            pass
        cb = getattr(self, "_fade_on_finished", None)
        if cb is not None:
            try:
                anim.finished.disconnect(cb)
            except (RuntimeError, TypeError):
                pass
            self._fade_on_finished = None
        self._fade_animation = None

    def _animate_opacity(
        self,
        start: float,
        end: float,
        *,
        duration: int = 300,
        easing=None,
        on_finished=None,
    ) -> None:
        """Run a single opacity animation on the notification fade effect."""
        self._stop_fade_animation()
        start = max(0.0, min(1.0, float(start)))
        end = max(0.0, min(1.0, float(end)))
        if abs(start - end) < 0.01:
            self._fade_effect.setOpacity(end)
            if on_finished and end <= 0.01:
                on_finished()
            return
        self._fade_effect.setOpacity(start)
        anim = QPropertyAnimation(self._fade_effect, b"opacity", self)
        anim.setDuration(duration)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(easing or QEasingCurve.Type.OutCubic)
        self._fade_on_finished = on_finished
        if on_finished:
            anim.finished.connect(on_finished)
        self._fade_animation = anim
        anim.start()

    def _fade_in(self, *, replace: bool = False):
        """Fade in animation. When replacing visible content, avoid resetting to 0 (prevents flicker)."""
        if not self._fade_enabled():
            self._stop_fade_animation()
            self._fade_effect.setOpacity(1.0)
            self.show()
            return

        if replace and self.isVisible():
            current = self._opacity()
            if current >= 0.95:
                self._fade_effect.setOpacity(1.0)
                return
            # Mid fade-out or partial fade-in: animate back to full opacity quickly.
            self._animate_opacity(
                current,
                1.0,
                duration=150,
                easing=QEasingCurve.Type.OutCubic,
            )
            return

        self._stop_fade_animation()
        self._fade_effect.setOpacity(0.0)
        self.show()
        self._animate_opacity(
            0.0,
            1.0,
            duration=300,
            easing=QEasingCurve.Type.OutCubic,
        )
    
    def dismiss(self):
        """Dismiss notification with fade out."""
        if self._dismiss_timer:
            self._dismiss_timer.stop()

        if not self._fade_enabled():
            self._stop_fade_animation()
            self._fade_effect.setOpacity(0.0)
            self.hide()
            return
        
        current = self._opacity()
        if not self.isVisible() or current <= 0.01:
            self._stop_fade_animation()
            self._fade_effect.setOpacity(0.0)
            self.hide()
            return

        def _hide_after_fade():
            self._fade_effect.setOpacity(0.0)
            self.hide()

        self._animate_opacity(
            current,
            0.0,
            duration=300,
            easing=QEasingCurve.Type.InCubic,
            on_finished=_hide_after_fade,
        )

