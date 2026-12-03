"""WebEngine JS callback / tracklist diagnostic."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QUrl, QTimer, QEventLoop
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

from modules.qt_compat import webengine_page_run_javascript
from modules.bandcamp_tracklist_extract import TRACKLIST_EXTRACT_JS

URL = "https://amosroddy.bandcamp.com/album/citizen-sleeper-2-starward-vector-original-soundtrack"
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1"
)


class TestPage(QWebEnginePage):
    def runJavaScript(self, script, *args):
        return webengine_page_run_javascript(self, script, *args)


def run_js_sync(page, script, timeout_ms=10000):
    result = {"value": None}

    loop = QEventLoop()

    def on_result(val):
        result["value"] = val
        loop.quit()

    page.runJavaScript(script, on_result)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    return result["value"]


def main():
    app = QApplication(sys.argv)
    profile = QWebEngineProfile.defaultProfile()
    profile.setHttpUserAgent(MOBILE_UA)

    view = QWebEngineView()
    page = TestPage(profile, view)
    view.setPage(page)

    load_state = {"done": False, "ok": False}
    load_loop = QEventLoop()

    def on_load(ok):
        load_state["done"] = True
        load_state["ok"] = ok
        load_loop.quit()

    page.loadFinished.connect(on_load)
    view.load(QUrl(URL))
    QTimer.singleShot(15000, load_loop.quit)
    load_loop.exec()

    print("=== WebEngine JS diagnostic ===")
    print("URL:", URL)
    print("UA:", MOBILE_UA)
    print("loadFinished received:", load_state["done"], "ok:", load_state["ok"])
    if not load_state["done"]:
        print("ERROR: timed out waiting up to 15s for loadFinished")
        return 1

    r1 = run_js_sync(page, "(function(){ return [1,2,3]; })();")
    print("JS [1,2,3] result:", repr(r1), "type:", type(r1).__name__)

    r2 = run_js_sync(
        page,
        'document.querySelector("#tracklist") ? "found" : "missing"',
    )
    print('JS #tracklist check:', repr(r2))

    r3 = run_js_sync(page, TRACKLIST_EXTRACT_JS)
    print("TRACKLIST_EXTRACT_JS type:", type(r3).__name__)
    if isinstance(r3, list):
        print("TRACKLIST_EXTRACT_JS len:", len(r3))
        if r3:
            print("TRACKLIST_EXTRACT_JS first item:", repr(r3[0]))
    else:
        print("TRACKLIST_EXTRACT_JS value:", repr(r3))

    r4 = run_js_sync(
        page,
        "window.TralbumData && window.TralbumData.trackinfo ? window.TralbumData.trackinfo.length : -1",
    )
    print(
        "TralbumData.trackinfo.length:",
        repr(r4),
        "type:",
        type(r4).__name__,
    )

    QTimer.singleShot(100, app.quit)
    app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
