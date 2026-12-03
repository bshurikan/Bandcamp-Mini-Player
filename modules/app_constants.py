"""Application constants (window, playlist, timer intervals). No Qt, no logging."""

# User-facing product name (window titles, About, tray, QApplication name, dialogs).
APP_DISPLAY_NAME = "Bandcamp Mini Player"
# Prior product name — AppData migration, window-title detection, docs.
APP_DISPLAY_NAME_LEGACY = "Beni's Bandcamp Player"
# Qt org / AppData parent folder (Roaming\<org>\<app>).
APP_ORGANIZATION_NAME = "Bandcamp Tools"
# Windows AppUserModelID + desktop file id (jump lists / taskbar grouping).
APP_ID = "bshurikan.BandcampMiniPlayer"
APP_ID_LEGACY = "bshurikan.BeniBandcampPlayer"
# Frozen launcher / helper exe basename until the next packaged release renames it.
APP_EXE_NAME = "Beni's Bandcamp Player.exe"
# Task Manager / setproctitle label for the enrichment helper process.
APP_HELPER_PROCESS_TITLE = "Bandcamp Mini Player Helper"
# Single-instance lock folder under %APPDATA% (and legacy folder to honor).
APP_LOCK_DIR_NAME = APP_DISPLAY_NAME
APP_LOCK_DIR_NAME_LEGACY = APP_DISPLAY_NAME_LEGACY
# GitHub (releases + source). Old slug redirects after rename.
GITHUB_OWNER = "bshurikan"
GITHUB_REPO = "Bandcamp-Mini-Player"
GITHUB_REPO_LEGACY = "Beni-BandcampPlayer"
GITHUB_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_URL_LEGACY = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO_LEGACY}"

# Window constants
WINDOW_DEFAULT_WIDTH = 260
WINDOW_DEFAULT_HEIGHT = 640
WINDOW_MIN_WIDTH = 260
WINDOW_MIN_HEIGHT = 150
WINDOW_MAX_WIDTH = 260
# Qt-widgets mode window heights (regular uses a taller layout than WINDOW_DEFAULT_HEIGHT).
REGULAR_MODE_WINDOW_HEIGHT = 650
MINI_MODE_COVER_HEIGHT = 260
MICRO_MODE_PLAYER_FALLBACK_HEIGHT = 140
MINI_MICRO_PLAYLIST_EXPANDED_HEIGHT = 230

# Mini/micro player strip background (settings key: mini_micro_player_background)
MINI_MICRO_PLAYER_BG_BLURRED = "blurred"
MINI_MICRO_PLAYER_BG_TRANSPARENT = "transparent"
MINI_MICRO_PLAYER_BG_SOLID = "solid"
MINI_MICRO_PLAYER_BG_DEFAULT = MINI_MICRO_PLAYER_BG_BLURRED
MINI_MICRO_PLAYER_BG_MODES = (
    MINI_MICRO_PLAYER_BG_BLURRED,
    MINI_MICRO_PLAYER_BG_TRANSPARENT,
    MINI_MICRO_PLAYER_BG_SOLID,
)
MINI_MICRO_PLAYER_OVERLAY_ALPHA = 0.70  # blurred + transparent modes

# Image viewer floating chrome (settings key: image_viewer_ui_background)
IMAGE_VIEWER_UI_BG_BLURRED = "blurred"
IMAGE_VIEWER_UI_BG_TRANSPARENT = "transparent"
IMAGE_VIEWER_UI_BG_SOLID = "solid"
IMAGE_VIEWER_UI_BG_DEFAULT = IMAGE_VIEWER_UI_BG_TRANSPARENT  # blurred is opt-in
IMAGE_VIEWER_UI_BG_MODES = (
    IMAGE_VIEWER_UI_BG_BLURRED,
    IMAGE_VIEWER_UI_BG_TRANSPARENT,
    IMAGE_VIEWER_UI_BG_SOLID,
)
IMAGE_VIEWER_UI_OVERLAY_ALPHA = 0.85  # transparent + blurred modes (theme bg_main over blur, like mini/micro)
IMAGE_VIEWER_UI_BLUR_RADIUS = 10  # IV chrome blur
IMAGE_VIEWER_UI_BLUR_MAX_SIZE = 128  # max blur dimension (downscale larger panels for CPU)

# Playlist constants
PLAYLIST_MIN_HEIGHT = 100
PLAYLIST_MAX_HEIGHT = 600
# Fixed expanded height for attached playlist (not user-resizable).
PLAYLIST_ATTACHED_EXPANDED_HEIGHT = 230  # mini and micro
PLAYLIST_REGULAR_ATTACHED_EXPANDED_HEIGHT = PLAYLIST_ATTACHED_EXPANDED_HEIGHT - 1  # regular: 229px
PLAYLIST_DEFAULT_HEIGHT = PLAYLIST_REGULAR_ATTACHED_EXPANDED_HEIGHT
# Regular mode: expand-from-minimized uses _restore_height minus this trim so the playlist
# does not grow a few px taller than the pre-minimize layout (avoids nudging the floating player).
# Extra px to subtract when expanding from the 37px strip (includes ~4px resize handle
# reappearing above the sidebar; tune if the floating player still shifts).
PLAYLIST_REGULAR_EXPAND_HEIGHT_TRIM = 0
# Attached minimized strip (title bar row + symmetric outer margins); fixed, not measured.
PLAYLIST_MINIMIZED_STRIP_HEIGHT = 37
PLAYLIST_MINIMIZED_STRIP_MARGIN_V = 3  # top and bottom margin on sidebar layout when minimized (attached)
PLAYLIST_MINIMIZED_TITLE_ROW_HEIGHT = 22  # tab buttons / icons row (fixed size in setup_ui)

# Album-list search + "enrich lists for search" backfill. Off: Bandcamp challenge-walls the bulk
# fetches it depends on, it was slow, and rarely used. Hides the search button / Ctrl+F / enrich menu
# items, forces auto-enrich off, skips search-facet warm/prewarm/disk flush, skips startup helper /
# Job B arming, skips search-field piggyback writes, and slims LibraryIndex to list counts + URLs.
# In-process session thumbnail hydrate still runs. Flip True to restore search + helper enrich.
PLAYLIST_SEARCH_ENABLED = False

# Timer intervals (milliseconds)
PLAYBACK_CHECK_INTERVAL = 1000  # 1 second
PLAYBACK_UI_POLL_INTERVAL_MS = 200  # Regular player progress/metadata poll
PLAYBACK_UI_POLL_SLOW_INTERVAL_MS = 1000  # Same poll when regular UI is hidden (mini/micro)
# When finish flags are merged into the fast UI poll, process them every N ticks (~1s).
PLAYBACK_FINISH_MERGED_POLL_TICKS = 5
ADDRESS_BAR_HIDE_DELAY = 150
ADDRESS_BAR_SHOW_DELAY = 600
OVERLAY_FADE_DURATION = 150
PAGE_FADE_DURATION = 150

# Animation durations (milliseconds)
LOADING_ANIMATION_DURATION = 1500
PULSE_ANIMATION_DURATION = 1500
