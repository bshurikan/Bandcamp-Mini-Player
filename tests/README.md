# Playback contract tests

Pure-Python tests for shuffle/repeat boundary decisions and album-shuffle session stacks. They do **not** start the app or WebEngine.

From the project root:

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -v
```

Logic lives in `modules/playback_navigation.py` and `modules/album_shuffle_session.py`; `PlayerWindow` and `PlaylistSidebar` delegate to those modules.
