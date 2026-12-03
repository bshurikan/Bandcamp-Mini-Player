# -*- coding: utf-8 -*-
"""
Bandcamp Mini Player - Theme system.
Semantic palette keys; Dark/Light built-in themes; Custom themes from .css in Themes folder.
"""

from pathlib import Path
import re

from modules.utils import progress_bar_groove_background

# Semantic palette keys (used in stylesheet builders and custom .css :root variables).
# CSS custom themes use --key-name (hyphens); we map to key_name (underscores).
PALETTE_KEYS = [
    "bg_main",
    "bg_raised",
    "bg_hover",
    "bg_pressed",
    "bg_overlay",
    "text_primary",
    "text_secondary",
    "text_disabled",
    "accent",
    "accent_hover",
    "accent_muted",
    "border",
    "border_strong",
    "loading_accent",
    "icon_default",
]

# Built-in dark theme (current app look).
DARK_THEME = {
    "bg_main": "#2b2b2b",
    "bg_raised": "#1a1a1a",
    "bg_hover": "#3a3a3a",
    "bg_pressed": "#4a4a4a",
    "bg_overlay": "#212121",
    "text_primary": "#e0e0e0",
    "text_secondary": "#b0b0b0",
    "text_disabled": "#666666",
    "accent": "#4a90e2",
    "accent_hover": "#6bb3ff",
    "accent_muted": "#3a7bc8",
    "border": "#3a3a3a",
    "border_strong": "#4a4a4a",
    "loading_accent": "#1da0c3",
    "icon_default": "#e0e0e0",
}

# Built-in light theme.
LIGHT_THEME = {
    "bg_main": "#f0f0f0",
    "bg_raised": "#ffffff",
    "bg_hover": "#e8e8e8",
    "bg_pressed": "#d0d0d0",
    "bg_overlay": "#f5f5f5",
    "text_primary": "#1e1e1e",
    "text_secondary": "#505050",
    "text_disabled": "#909090",
    "accent": "#2563eb",
    "accent_hover": "#3b82f6",
    "accent_muted": "#1d4ed8",
    "border": "#d0d0d0",
    "border_strong": "#a0a0a0",
    "loading_accent": "#0ea5e9",
    "icon_default": "#1e1e1e",
}


def _css_var_to_key(var_name):
    """Convert --bg-main to bg_main."""
    s = var_name.strip()
    if s.startswith("--"):
        s = s[2:]
    return s.replace("-", "_").strip()


def parse_custom_theme(css_content):
    """
    Parse CSS content for :root { --key-name: #hex; ... }.
    Returns a dict of key_name -> hex string. Missing keys are not included.
    """
    out = {}
    # Match --var-name: #hex or --var-name: #hex;
    pattern = re.compile(
        r"--([a-zA-Z0-9_-]+)\s*:\s*(#[0-9A-Fa-f]{3,6})\s*;?",
        re.IGNORECASE
    )
    for m in pattern.finditer(css_content):
        var_name = m.group(1)
        hex_val = m.group(2)
        key = _css_var_to_key("--" + var_name)
        if key in PALETTE_KEYS:
            if len(hex_val) == 4:  # #RGB -> #RRGGBB
                hex_val = "#" + hex_val[1] * 2 + hex_val[2] * 2 + hex_val[3] * 2
            out[key] = hex_val
    return out


# Cache for load_custom_theme to avoid repeated disk reads when switching themes (cleared on write/rename/delete).
_custom_theme_cache = {}


def clear_theme_cache():
    """Clear the custom theme palette cache. Call after writing, renaming, or deleting a theme file."""
    _custom_theme_cache.clear()


# Cache for find_album_stem_by_url: url_norm -> (stem, path). Cleared when Album folder is modified.
_album_url_stem_cache = {}


def clear_album_url_cache():
    """Clear the Album URL -> theme cache. Call after writing, moving, or deleting a theme in the Album folder."""
    _album_url_stem_cache.clear()


def _album_stem_cache_entry_valid(stem, path) -> bool:
    """True when a cached Album lookup still points at an existing .css on disk."""
    if not stem:
        return False
    if path is None:
        return False
    try:
        p = path if isinstance(path, Path) else Path(path)
        return p.is_file() and p.suffix.lower() == ".css"
    except Exception:
        return False


def _prune_stale_album_url_cache_entries():
    """Drop cache rows whose theme file was removed outside the app (e.g. Explorer delete)."""
    stale = [
        key
        for key, entry in list(_album_url_stem_cache.items())
        if entry[0] and not _album_stem_cache_entry_valid(entry[0], entry[1])
    ]
    for key in stale:
        _album_url_stem_cache.pop(key, None)


def load_custom_theme(css_path):
    """
    Load a custom theme from a .css file.
    Returns a dict (key -> hex) for found keys; empty dict on error.
    Uses a cache to avoid repeated disk reads when switching themes; cache is cleared on write/rename/delete.
    """
    path = Path(css_path).resolve()
    if not path.exists() or path.suffix.lower() != ".css":
        return {}
    key = str(path)
    if key in _custom_theme_cache:
        return dict(_custom_theme_cache[key])
    try:
        with open(path, "r", encoding="utf-8") as f:
            result = parse_custom_theme(f.read())
        _custom_theme_cache[key] = result
        return dict(result)
    except Exception:
        return {}


# Subfolder name for deleted themes (excluded from folder list; restore moves back to original folder).
DELETED_FOLDER_NAME = "Deleted"


def get_color_scheme_dir():
    """Return the Themes directory (app root, next to main script)."""
    return Path(__file__).resolve().parent.parent / "Themes"


def get_color_scheme_folders():
    """
    Return list of subfolder names under Themes (directories only), excluding Deleted.
    Sorted alphabetically; empty if dir does not exist.
    """
    base = get_color_scheme_dir()
    if not base.exists():
        return []
    out = []
    for p in base.iterdir():
        if p.is_dir() and p.name != DELETED_FOLDER_NAME:
            out.append(p.name)
    return sorted(out)


def get_custom_themes_in_folder(folder_name):
    """
    Scan Themes/<folder_name> for .css files.
    Returns list of (display_name, stem). Returns [] if folder missing or invalid.
    """
    if not folder_name or folder_name == DELETED_FOLDER_NAME:
        return []
    folder = get_color_scheme_dir() / folder_name
    return _scan_custom_themes_in(folder)


def _scan_custom_themes_in(folder):
    """Scan a folder for .css files. Returns list of (display_name, stem)."""
    if not folder.exists():
        return []
    result = []
    for f in sorted(folder.glob("*.css")):
        stem = f.stem
        if stem.startswith("Scheme_"):
            display = stem[7:].replace("_", " ")
        else:
            display = stem.replace("_", " ")
        result.append((display, stem))
    return result


def get_custom_dark_themes():
    """Scan Themes/Dark for .css files. Returns list of (display_name, stem)."""
    return _scan_custom_themes_in(get_color_scheme_dir() / "Dark")


def get_custom_light_themes():
    """Scan Themes/Light for .css files. Returns list of (display_name, stem)."""
    return _scan_custom_themes_in(get_color_scheme_dir() / "Light")


def get_available_custom_themes():
    """
    Scan Themes/Dark for .css files (backward compat: old "custom" = custom dark).
    Returns a list of (display_name, stem).
    """
    return get_custom_dark_themes()


def _key_to_css_var(key):
    """Convert bg_main to --bg-main."""
    return "--" + key.replace("_", "-")


def write_theme_css(folder_name, stem, palette_dict, saved_from_url=None):
    """
    Write a palette dict to Themes/<folder_name>/<stem>.css as :root { --key: #hex; }.
    If saved_from_url is set, writes a first-line comment /* saved-from-url: <url> */ for duplicate detection.
    Creates the folder if needed. Keys must be in PALETTE_KEYS.
    Returns True on success, False on error.
    """
    if not folder_name or folder_name == DELETED_FOLDER_NAME:
        return False
    base = get_color_scheme_dir()
    folder = base / folder_name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{stem}.css"
        lines = []
        if saved_from_url and isinstance(saved_from_url, str) and saved_from_url.strip():
            lines.append(f"/* saved-from-url: {saved_from_url.strip()} */")
        lines.append(":root {")
        for k in PALETTE_KEYS:
            v = palette_dict.get(k)
            if v and isinstance(v, str) and v.startswith("#"):
                lines.append(f"  {_key_to_css_var(k)}: {v};")
        lines.append("}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        clear_theme_cache()
        if folder_name == "Album":
            clear_album_url_cache()
        return True
    except Exception:
        return False


def get_saved_from_url_in_css(css_path):
    """
    Read first line of a .css file; if it matches /* saved-from-url: ... */ return the URL string, else None.
    """
    path = Path(css_path)
    if not path.exists() or path.suffix.lower() != ".css":
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            first = f.readline().strip()
    except Exception:
        return None
    prefix = "/* saved-from-url:"
    suffix = "*/"
    if first.startswith(prefix) and first.endswith(suffix):
        return first[len(prefix): -len(suffix)].strip()
    return None


def _normalize_url_for_album_match(url):
    """Normalize URL for matching saved-from-url (https, no fragment, no query, no trailing slash)."""
    if not url or not isinstance(url, str):
        return ""
    from modules.utils import normalize_bandcamp_page_url

    return normalize_bandcamp_page_url(url, lowercase=False)


def find_album_stem_by_url(url):
    """
    If url is empty, return None.
    Otherwise resolve Themes/Album theme for this URL (cached after first scan).
    URLs are normalized (https, no fragment, no trailing slash) before comparison.
    Returns (stem, path) of first match, or (None, None).
    """
    if not url or not isinstance(url, str) or not url.strip():
        return None, None
    url_norm = _normalize_url_for_album_match(url)
    if not url_norm:
        return None, None
    _prune_stale_album_url_cache_entries()
    if url_norm in _album_url_stem_cache:
        stem, path = _album_url_stem_cache[url_norm]
        if stem and _album_stem_cache_entry_valid(stem, path):
            return stem, path
        _album_url_stem_cache.pop(url_norm, None)
    album_dir = get_color_scheme_dir() / "Album"
    if not album_dir.exists():
        _album_url_stem_cache[url_norm] = (None, None)
        return None, None
    for f in sorted(album_dir.glob("*.css")):
        stored = get_saved_from_url_in_css(f)
        if stored:
            u = _normalize_url_for_album_match(stored)
            if u and u not in _album_url_stem_cache:
                _album_url_stem_cache[u] = (f.stem, f)
    result = _album_url_stem_cache.get(url_norm, (None, None))
    if result[0] and not _album_stem_cache_entry_valid(result[0], result[1]):
        result = (None, None)
    _album_url_stem_cache[url_norm] = result  # cache hit or miss so we don't rescan
    return result


def find_album_stem_by_urls(urls):
    """Try several page URLs (e.g. track + album cache key) for a saved Album theme match."""
    for url in urls or []:
        if not url:
            continue
        stem, path = find_album_stem_by_url(url)
        if stem:
            return stem, path
    return None, None


def get_deleted_dir():
    """Return Themes/Deleted path."""
    return get_color_scheme_dir() / DELETED_FOLDER_NAME


def move_theme_to_deleted(folder_name, stem):
    """
    Move Themes/<folder_name>/<stem>.css to Themes/Deleted/<folder_name>/<stem>.css.
    Creates Deleted/<folder_name> if needed. If a file with the same name already exists
    in Deleted/<folder_name>, uses a unique name by appending _2, _3, etc.
    Returns True on success.
    """
    if not folder_name or not stem or folder_name == DELETED_FOLDER_NAME:
        return False
    base = get_color_scheme_dir()
    src = base / folder_name / f"{stem}.css"
    dest_dir = base / DELETED_FOLDER_NAME / folder_name
    if not src.exists():
        return False
    dest = dest_dir / f"{stem}.css"
    if dest.exists():
        n = 2
        while True:
            candidate_stem = f"{stem}_{n}"
            candidate_dest = dest_dir / f"{candidate_stem}.css"
            if not candidate_dest.exists():
                dest = candidate_dest
                break
            n += 1
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        src.rename(dest)
        clear_theme_cache()
        if folder_name == "Album":
            clear_album_url_cache()
        return True
    except Exception:
        return False


def list_deleted_themes():
    """
    Scan Themes/Deleted for .css files (in Deleted/<folder>/<stem>.css).
    Returns list of (folder_name, stem, display_name) for restore UI.
    """
    deleted = get_deleted_dir()
    if not deleted.exists():
        return []
    result = []
    for folder_path in sorted(deleted.iterdir()):
        if not folder_path.is_dir():
            continue
        folder_name = folder_path.name
        for f in sorted(folder_path.glob("*.css")):
            stem = f.stem
            if stem.startswith("Scheme_"):
                display = stem[7:].replace("_", " ")
            else:
                display = stem.replace("_", " ")
            result.append((folder_name, stem, display))
    return result


def restore_deleted_theme(folder_name, stem):
    """
    Move Themes/Deleted/<folder_name>/<stem>.css back to Themes/<folder_name>/<stem>.css.
    Creates <folder_name> if needed. If destination already exists, it is overwritten.
    Returns True on success.
    """
    if not folder_name or not stem:
        return False
    base = get_color_scheme_dir()
    src = base / DELETED_FOLDER_NAME / folder_name / f"{stem}.css"
    dest_dir = base / folder_name
    dest = dest_dir / f"{stem}.css"
    if not src.exists():
        return False
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        src.rename(dest)
        clear_theme_cache()
        if folder_name == "Album":
            clear_album_url_cache()
        return True
    except Exception:
        return False


def permanently_delete_theme(folder_name, stem):
    """
    Permanently delete Themes/Deleted/<folder_name>/<stem>.css.
    Returns True on success.
    """
    if not folder_name or not stem:
        return False
    base = get_color_scheme_dir()
    path = base / DELETED_FOLDER_NAME / folder_name / f"{stem}.css"
    if not path.exists():
        return False
    try:
        path.unlink()
        clear_theme_cache()
        return True
    except Exception:
        return False


def rename_theme(folder_name, old_stem, new_stem):
    """
    Rename Themes/<folder_name>/<old_stem>.css to <new_stem>.css in the same folder.
    Returns True on success. Returns False if source missing, or if destination exists (caller may prompt overwrite).
    """
    if not folder_name or not old_stem or not new_stem or folder_name == DELETED_FOLDER_NAME:
        return False
    if old_stem == new_stem:
        return True
    base = get_color_scheme_dir()
    folder = base / folder_name
    src = folder / f"{old_stem}.css"
    dest = folder / f"{new_stem}.css"
    if not src.exists():
        return False
    if dest.exists():
        return False
    try:
        src.rename(dest)
        clear_theme_cache()
        if folder_name == "Album":
            clear_album_url_cache()
        return True
    except Exception:
        return False


def ensure_color_scheme_folder(folder_name):
    """
    Create Themes/<folder_name> if it does not exist.
    Returns True if folder exists (or was created). False if folder_name is invalid or reserved.
    """
    if not folder_name or folder_name.strip() == "" or folder_name == DELETED_FOLDER_NAME:
        return False
    folder_name = folder_name.strip()
    base = get_color_scheme_dir()
    folder = base / folder_name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        return True
    except Exception:
        return False


def move_theme_to_folder(old_folder, stem, new_folder):
    """
    Move Themes/<old_folder>/<stem>.css to Themes/<new_folder>/<stem>.css.
    Preserves file contents (including saved-from-url comment). Creates new_folder if needed.
    Returns True on success. Returns False if source missing or if destination exists (caller may overwrite).
    """
    if not old_folder or not stem or not new_folder or old_folder == DELETED_FOLDER_NAME or new_folder == DELETED_FOLDER_NAME:
        return False
    if old_folder == new_folder:
        return True
    base = get_color_scheme_dir()
    src = base / old_folder / f"{stem}.css"
    if not src.exists():
        return False
    dest_dir = base / new_folder
    dest = dest_dir / f"{stem}.css"
    if dest.exists():
        return False
    try:
        custom = load_custom_theme(src)
        base = dict(LIGHT_THEME if old_folder == "Light" else DARK_THEME)
        for k, v in custom.items():
            base[k] = v
        if "accent_hover" not in custom and base.get("accent"):
            base["accent_hover"] = base["accent"]
        saved_from_url = get_saved_from_url_in_css(src)
        if not ensure_color_scheme_folder(new_folder):
            return False
        if not write_theme_css(new_folder, stem, base, saved_from_url=saved_from_url):
            return False
        src.unlink()
        clear_theme_cache()
        if old_folder == "Album" or new_folder == "Album":
            clear_album_url_cache()
        return True
    except Exception:
        return False


def menu_stylesheet(p):
    """Build QMenu stylesheet string from palette dict (for settings menu and playlist menus)."""
    bg = p.get("bg_main", "#2b2b2b")
    fg = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    accent_hover = p.get("accent_hover", accent)
    disabled = p.get("text_disabled", "#666")
    scroll_handle = accent
    scroll_handle_hover = accent_hover
    # Contrasting text on accent (white on dark accent, dark on light) like playlist items
    text_on_accent = "#ffffff" if _luminance_hex(accent) <= 0.5 else "#1e1e1e"
    # Match unfilled progress track (softer than raw accent for hairline separators)
    menu_separator = progress_bar_groove_background(bg, accent)
    return f"""
        QMenu {{
            background-color: {bg};
            color: {fg};
            border: 1px solid {accent};
            border-radius: 4px;
            padding: 4px 3px;
        }}
        QMenu::item {{
            padding: 6px 20px;
            margin: 1px 2px;
            border-radius: 5px;
            color: {fg};
            background-color: transparent;
        }}
        QMenu::item:selected {{
            background-color: {accent};
            color: {text_on_accent};
        }}
        QMenu::item:disabled {{
            color: {disabled};
        }}
        QMenu#bandcampPlayerSettingsMenu::item:disabled {{
            color: {accent};
        }}
        QMenu::separator {{
            height: 1px;
            background-color: {menu_separator};
            margin: 4px 8px;
        }}
        QMenu QScrollBar:vertical {{
            background-color: {bg};
            width: 10px;
            margin: 0px;
            border: none;
        }}
        QMenu QScrollBar::handle:vertical {{
            background-color: {scroll_handle};
            min-height: 24px;
            border-radius: 2px;
            margin: 2px 3px;
        }}
        QMenu QScrollBar::handle:vertical:hover {{
            background-color: {scroll_handle_hover};
            margin: 2px 2px;
            border-radius: 3px;
        }}
        QMenu QScrollBar::handle:vertical:pressed {{
            background-color: {scroll_handle};
        }}
        QMenu QScrollBar::add-line:vertical, QMenu QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QMenu QScrollBar::add-page:vertical, QMenu QScrollBar::sub-page:vertical {{
            background: none;
        }}
    """


def combobox_popup_view_stylesheet(p):
    """Stylesheet for QComboBox dropdown list (QAbstractItemView)."""
    bg = p.get("bg_main", "#2b2b2b")
    fg = p.get("text_primary", "#e0e0e0")
    accent = p.get("accent", "#4a90e2")
    text_on_accent = "#ffffff" if _luminance_hex(accent) <= 0.5 else "#1e1e1e"
    return f"""
        QAbstractItemView {{
            background-color: {bg};
            color: {fg};
            border: 1px solid {accent};
            border-radius: 4px;
            selection-background-color: {accent};
            selection-color: {text_on_accent};
            outline: none;
            padding: 2px;
        }}
    """


def combobox_popup_container_stylesheet(p):
    """Stylesheet for the top-level QComboBox popup frame (Windows)."""
    bg = p.get("bg_main", "#2b2b2b")
    accent = p.get("accent", "#4a90e2")
    return f"""
        QWidget {{
            background-color: {bg};
            border: 1px solid {accent};
            border-radius: 4px;
        }}
    """


def _luminance_hex(hex_color):
    """Relative luminance of a hex color (0 = dark, 1 = light). WCAG-style."""
    if not hex_color or not isinstance(hex_color, str):
        return 0.0
    hex_color = hex_color.strip().lstrip("#")
    if len(hex_color) < 6:
        return 0.0
    try:
        r = int(hex_color[0:2], 16) / 255.0
        g = int(hex_color[2:4], 16) / 255.0
        b = int(hex_color[4:6], 16) / 255.0
    except ValueError:
        return 0.0

    def gamma(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = gamma(r), gamma(g), gamma(b)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def get_current_palette(settings, custom_theme_stem=None, album_colors=None):
    """
    Return the full palette dict for the current theme.
    settings: dict with 'theme' ('dark'|'light'|'album'|'custom'|'custom_dark'|'custom_light'|'custom_folder')
      and optionally 'custom_theme' (stem), 'custom_theme_folder' (folder name for custom_folder).
    custom_theme_stem: when theme is custom/custom_dark/custom_light/custom_folder, the .css stem.
    album_colors: when theme is 'album', optional dict of key -> hex (from page); missing keys fallback to dark.
    """
    theme = (settings or {}).get("theme", "light")
    if theme not in ("dark", "light", "album", "custom", "custom_dark", "custom_light", "custom_folder"):
        theme = "light"
    # Legacy: "custom" treated as custom_dark (load from Dark/ folder)
    if theme == "custom":
        theme = "custom_dark"

    if theme == "dark":
        base = dict(DARK_THEME)
    elif theme == "light":
        base = dict(LIGHT_THEME)
    elif theme == "album" and album_colors:
        base = dict(DARK_THEME)
        for k, v in album_colors.items():
            if k in PALETTE_KEYS and v:
                base[k] = v
        # Ensure readable text on album bg: derive text_primary from bg_main luminance if not set
        if base.get("bg_main") and "text_primary" not in album_colors:
            lum = _luminance_hex(base["bg_main"])
            base["text_primary"] = "#1e1e1e" if lum > 0.5 else "#e0e0e0"
            base["icon_default"] = base["text_primary"]
        # Use theme accent for accent_hover when album doesn't define it (so hover uses album color, not default blue)
        if "accent_hover" not in album_colors and base.get("accent"):
            base["accent_hover"] = base["accent"]
    elif theme == "custom_folder":
        folder_name = (settings or {}).get("custom_theme_folder") or ""
        stem = custom_theme_stem or (settings or {}).get("custom_theme") or ""
        if folder_name and stem:
            folder = get_color_scheme_dir() / folder_name
            css_path = folder / f"{stem}.css"
            custom = load_custom_theme(css_path)
            base = dict(LIGHT_THEME if folder_name == "Light" else DARK_THEME)
            for k, v in custom.items():
                base[k] = v
            if "accent_hover" not in custom and base.get("accent"):
                base["accent_hover"] = base["accent"]
        else:
            base = dict(DARK_THEME)
    elif theme == "custom_dark" and custom_theme_stem:
        folder = get_color_scheme_dir() / "Dark"
        css_path = folder / f"{custom_theme_stem}.css"
        custom = load_custom_theme(css_path)
        base = dict(DARK_THEME)
        for k, v in custom.items():
            base[k] = v
        if "accent_hover" not in custom and base.get("accent"):
            base["accent_hover"] = base["accent"]
    elif theme == "custom_light" and custom_theme_stem:
        folder = get_color_scheme_dir() / "Light"
        css_path = folder / f"{custom_theme_stem}.css"
        custom = load_custom_theme(css_path)
        base = dict(LIGHT_THEME)
        for k, v in custom.items():
            base[k] = v
        if "accent_hover" not in custom and base.get("accent"):
            base["accent_hover"] = base["accent"]
    else:
        base = dict(DARK_THEME)

    # Ensure all keys present
    for key in PALETTE_KEYS:
        if key not in base:
            base[key] = DARK_THEME.get(key, "#2b2b2b")
    # On light backgrounds, ensure text_secondary is dark enough to read (custom/album may leave it as dark-theme grey)
    bg_lum = _luminance_hex(base.get("bg_main", "#2b2b2b"))
    if bg_lum > 0.5:
        secondary_lum = _luminance_hex(base.get("text_secondary", "#b0b0b0"))
        if secondary_lum > 0.4:
            base["text_secondary"] = LIGHT_THEME.get("text_secondary", "#505050")
    return base


def set_stylesheet_if_changed(widget, ss, stats=None):
    """Apply ``setStyleSheet`` only when the string differs (avoids Qt re-polish).

    Optional ``stats`` dict increments ``applied`` / ``skipped``. Returns True if applied.
    """
    if not widget or not hasattr(widget, "setStyleSheet"):
        return False
    try:
        if hasattr(widget, "styleSheet") and widget.styleSheet() == ss:
            if isinstance(stats, dict):
                stats["skipped"] = int(stats.get("skipped", 0) or 0) + 1
            return False
    except Exception:
        pass
    try:
        widget.setStyleSheet(ss)
        if isinstance(stats, dict):
            stats["applied"] = int(stats.get("applied", 0) or 0) + 1
        return True
    except RuntimeError:
        return False


def get_palette_for_settings_dialog(parent_window):
    """
    Return the palette to use for the Settings dialog.
    If settings_dialog_theme is 'same', returns parent_window.get_palette().
    Otherwise returns a palette for the chosen fixed theme: 'dark', 'light', or 'custom' (uses
    settings_dialog_theme_folder and settings_dialog_theme_stem).
    """
    if not parent_window or not getattr(parent_window, "settings", None):
        return dict(DARK_THEME) if DARK_THEME else {}
    settings = parent_window.settings
    mode = (settings.get("settings_dialog_theme") or "same").lower()
    if mode == "same":
        if hasattr(parent_window, "get_palette"):
            p = parent_window.get_palette()
            if p:
                return p
        return dict(DARK_THEME) if DARK_THEME else {}
    if mode == "dark":
        return get_current_palette({"theme": "dark"})
    if mode == "light":
        return get_current_palette({"theme": "light"})
    if mode == "custom":
        folder = settings.get("settings_dialog_theme_folder") or ""
        stem = settings.get("settings_dialog_theme_stem") or ""
        if folder and stem:
            return get_current_palette(
                {"theme": "custom_folder", "custom_theme_folder": folder, "custom_theme": stem},
                custom_theme_stem=stem,
            )
    return dict(DARK_THEME) if DARK_THEME else {}
