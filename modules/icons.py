"""FontAwesome icons via qtawesome. Requires PySide6 (for QApplication for prefix detection)."""

import sys
import subprocess
import logging
from collections import OrderedDict
from PySide6.QtWidgets import QApplication

logger = logging.getLogger(__name__)

try:
    import qtawesome as qta
    HAS_QT_AWESOME = True
    FA_PREFIX = None
    _FA_PREFIX_DETECTED = False
except ImportError:
    HAS_QT_AWESOME = False
    FA_PREFIX = None
    _FA_PREFIX_DETECTED = False
    try:
        logger.info("qtawesome not found - attempting automatic installation...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "qtawesome>=1.2.0", "--quiet", "--disable-pip-version-check"]
        )
        import qtawesome as qta
        HAS_QT_AWESOME = True
        logger.info("qtawesome installed successfully!")
    except Exception as e:
        logger.warning("Could not auto-install qtawesome: %s - falling back to emoji icons", e)
        HAS_QT_AWESOME = False
        qta = None


def _detect_fontawesome_prefix():
    """Detect which FontAwesome version is available (call after QApplication exists)."""
    global FA_PREFIX, _FA_PREFIX_DETECTED
    if _FA_PREFIX_DETECTED or not HAS_QT_AWESOME:
        return FA_PREFIX
    try:
        app = QApplication.instance()
        if app is None:
            return None
    except (AttributeError, TypeError, ValueError):
        return None
    try:
        try:
            qta.icon('fa5s.cog')
            FA_PREFIX = 'fa5s'
            _FA_PREFIX_DETECTED = True
            return FA_PREFIX
        except Exception:
            try:
                qta.icon('fa5.cog')
                FA_PREFIX = 'fa5'
                _FA_PREFIX_DETECTED = True
                return FA_PREFIX
            except Exception:
                try:
                    qta.icon('fa.cog')
                    FA_PREFIX = 'fa'
                    _FA_PREFIX_DETECTED = True
                    return FA_PREFIX
                except Exception:
                    FA_PREFIX = 'fa'
                    _FA_PREFIX_DETECTED = True
                    return FA_PREFIX
    except Exception:
        FA_PREFIX = 'fa'
        _FA_PREFIX_DETECTED = True
        return FA_PREFIX


# Memoize built icons by (name, color, scale). Menus/toolbars are rebuilt from scratch on every
# open with dozens of get_icon() calls; re-rendering each glyph from the font every time is the part
# that feels slow when the main thread is busy (e.g. startup backfill). QIcon is used read-only here
# (we never mutate a returned icon), so sharing one instance across call sites is safe.
#
# Bounded LRU: most call sites reuse a small set of (name, theme-color) keys, but some pass *per-album
# accent colors* (a unique color per release), which would otherwise grow this dict without bound for
# the life of the process. Capping it keeps the hot static icons resident while evicting the long tail
# of one-off accent-tinted icons.
_ICON_CACHE = OrderedDict()
_ICON_CACHE_MAX = 1024


def paint_icon_centered(painter, icon, rect, size=None) -> bool:
    """Paint a QIcon centered in *rect* with correct device-pixel-ratio handling.

    Prefer this over ``icon.pixmap(size * dpr)`` + ``drawPixmap``: that pattern often
    forgets ``setDevicePixelRatio`` and looks squished/blurry on mixed-DPI Windows.

    *size* is an optional logical edge (int) or ``QSize``. When omitted, paints a square
    of ``min(rect.width(), rect.height())`` so tall hit-targets (tracklist info column)
    do not stretch the glyph into a filled pill.
    """
    if painter is None or icon is None or rect is None:
        return False
    try:
        if icon.isNull():
            return False
    except Exception:
        return False
    try:
        from PySide6.QtCore import QRect, QSize, Qt

        try:
            r = QRect(rect)
        except Exception:
            r = rect
        if size is None:
            side = max(1, min(int(r.width()), int(r.height())))
            tw = th = side
        elif isinstance(size, int):
            tw = th = max(1, int(size))
        else:
            try:
                tw = max(1, int(size.width()))
                th = max(1, int(size.height()))
            except Exception:
                side = max(1, min(int(r.width()), int(r.height())))
                tw = th = side
        target = QRect(0, 0, tw, th)
        target.moveCenter(r.center())
        icon.paint(painter, target, Qt.AlignmentFlag.AlignCenter)
        return True
    except Exception:
        return False


def icon_pixmap_for_dpr(icon, logical_size, dpr: float = 1.0):
    """Return a QPixmap tagged with *dpr* for QPushButton.setIcon / manual blit.

    *logical_size* is a ``QSize`` (or int edge length) in device-independent pixels.
    """
    if icon is None:
        return None
    try:
        if icon.isNull():
            return None
    except Exception:
        return None
    try:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QPixmap
    except Exception:
        return None
    try:
        if isinstance(logical_size, int):
            logical_size = QSize(logical_size, logical_size)
        dpr = float(dpr) if dpr and dpr > 0.01 else 1.0
        phys_w = max(1, int(round(logical_size.width() * dpr)))
        phys_h = max(1, int(round(logical_size.height() * dpr)))
        pm = icon.pixmap(QSize(phys_w, phys_h))
        if pm is None or pm.isNull():
            pm = icon.pixmap(logical_size)
        if pm is None or pm.isNull():
            return None
        # qtawesome often returns a physical-size pixmap with DPR=1 — tag it so Qt scales correctly.
        try:
            cur = float(pm.devicePixelRatio())
        except Exception:
            cur = 1.0
        if abs(cur - dpr) > 0.01:
            pm.setDevicePixelRatio(dpr)
        return pm
    except Exception:
        return None


def get_icon(icon_name, color='#e0e0e0', scale_factor=None):
    """Get FontAwesome icon. Returns QIcon if successful, None if not available (memoized)."""
    if not HAS_QT_AWESOME or qta is None:
        return None
    if not _FA_PREFIX_DETECTED:
        _detect_fontawesome_prefix()
    if not FA_PREFIX:
        return None
    try:
        cache_key = (
            icon_name,
            color if isinstance(color, str) else str(color),
            scale_factor,
        )
    except Exception:
        cache_key = None
    if cache_key is not None:
        cached = _ICON_CACHE.get(cache_key)
        if cached is not None or cache_key in _ICON_CACHE:
            _ICON_CACHE.move_to_end(cache_key)  # mark most-recently-used
            return cached
    qta_kwargs = {"color": color}
    if scale_factor is not None:
        try:
            qta_kwargs["scale_factor"] = float(scale_factor)
        except (TypeError, ValueError):
            pass

    def _fetch(full_name):
        try:
            return qta.icon(full_name, **qta_kwargs)
        except TypeError:
            return qta.icon(full_name, color=color)

    def _resolve():
        try:
            if '.' in icon_name and (icon_name.startswith('fa') or icon_name.startswith('mdi') or
                                     icon_name.startswith('ph') or icon_name.startswith('msc') or icon_name.startswith('ei') or
                                     icon_name.startswith('ri')):
                full_name = icon_name
            else:
                full_name = f'{FA_PREFIX}.{icon_name}'
            icon = _fetch(full_name)
            if icon and not icon.isNull():
                return icon
            if FA_PREFIX != 'fa' and not ('.' in icon_name and (icon_name.startswith('fa') or icon_name.startswith('mdi') or
                                                                icon_name.startswith('ph') or icon_name.startswith('msc') or icon_name.startswith('ei') or
                                                                icon_name.startswith('ri'))):
                try:
                    fallback_icon = _fetch(f'fa.{icon_name}')
                    if fallback_icon and not fallback_icon.isNull():
                        return fallback_icon
                except Exception:
                    pass
            return None
        except Exception:
            if FA_PREFIX != 'fa' and not ('.' in icon_name and (icon_name.startswith('fa') or icon_name.startswith('mdi') or
                                                                icon_name.startswith('ph') or icon_name.startswith('msc') or icon_name.startswith('ei') or
                                                                icon_name.startswith('ri'))):
                try:
                    fallback_icon = _fetch(f'fa.{icon_name}')
                    if fallback_icon and not fallback_icon.isNull():
                        return fallback_icon
                except Exception:
                    pass
            return None

    result = _resolve()
    if cache_key is not None:
        _ICON_CACHE[cache_key] = result
        _ICON_CACHE.move_to_end(cache_key)
        while len(_ICON_CACHE) > _ICON_CACHE_MAX:
            _ICON_CACHE.popitem(last=False)  # evict least-recently-used
    return result


def get_shuffle_albums_icon(color="#e0e0e0"):
    """Shuffle albums: playing cards, slightly scaled up to match other shuffle icons."""
    scale = 1.22
    for name in ("mdi6.cards-playing", "mdi.cards-playing"):
        icon = get_icon(name, color=color, scale_factor=scale)
        if icon:
            return icon
    return get_icon("fa5s.compact-disc", color=color, scale_factor=1.15)


def get_shuffle_tracks_albums_icon(color="#e0e0e0", size=22):
    """Die face '3': solid fill with three equal transparent pips (like FA dice-three, without squashed corner)."""
    try:
        from PySide6.QtCore import Qt, QRectF
        from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap
    except ImportError:
        return None
    try:
        sz = max(12, int(size))
        pm = QPixmap(sz, sz)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(color)
        pad = sz * 0.10
        die = QRectF(pad, pad, sz - 2 * pad, sz - 2 * pad)
        corner = die.width() * 0.22
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(c))
        painter.drawRoundedRect(die, corner, corner)
        pip_r = sz * 0.09
        pip_centers = (
            (die.left() + die.width() * 0.28, die.top() + die.height() * 0.28),
            (die.center().x(), die.center().y()),
            (die.left() + die.width() * 0.72, die.top() + die.height() * 0.72),
        )
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setBrush(QBrush(Qt.GlobalColor.transparent))
        for cx, cy in pip_centers:
            painter.drawEllipse(QRectF(cx - pip_r, cy - pip_r, 2 * pip_r, 2 * pip_r))
        painter.end()
        return QIcon(pm)
    except Exception:
        return None


def get_chrome_image_viewer_icon(color: str = "#e0e0e0"):
    """Main-window title bar and nano chrome: fa6s.expand with fallbacks."""
    return (
        get_icon("fa6s.expand", color=color)
        or get_icon("mdi.fullscreen", color=color)
        or get_icon("mdi6.fullscreen", color=color)
        or get_icon("expand", color=color)
    )


def get_always_on_top_pin_icon(pinned: bool, color="#e0e0e0"):
    """Title bar / nano pin: Remix ``ri.pushpin-fill`` (off) vs ``ri.pushpin-2-fill`` (on); thumbtack if unavailable."""
    rid = "ri.pushpin-2-fill" if pinned else "ri.pushpin-fill"
    icon = get_icon(rid, color=color)
    if icon:
        return icon
    return get_icon("thumbtack", color=color)


def safe_getattr(obj, attr_name, default=None):
    """Safely get attribute from object, returning default if not found or None."""
    try:
        value = getattr(obj, attr_name, default)
        return value if value is not None else default
    except (AttributeError, TypeError):
        return default


def set_icon_safe(widget, icon_name, color='#e0e0e0', fallback_text=None):
    """Safely set icon on widget, falling back to text if icon fails."""
    if HAS_QT_AWESOME:
        icon = get_icon(icon_name, color=color)
        if icon:
            widget.setIcon(icon)
            return True
    if fallback_text:
        widget.setText(fallback_text)
    return False


REQUIRED_PYTHON_VERSION = (3, 11, 6)
