"""Browser-free playback backend: release model + QMediaPlayer engine.

UI-agnostic (QtCore/QtMultimedia only, no widgets) so both the Qt Widgets UI and a future
Qt Quick front-end can drive it.
"""

from modules.native.release import Release, ReleaseTrack, release_from_tralbum
from modules.native.engine import PlaybackEngine

__all__ = ["PlaybackEngine", "Release", "ReleaseTrack", "release_from_tralbum"]
