"""One-off: list Qt/PySide license artifacts in site-packages and optional dist _internal."""
from pathlib import Path
import sys

def scan(root: Path, label: str, max_hits: int = 40) -> None:
    if not root.is_dir():
        print(f"[{label}] missing: {root}")
        return
    patterns = (
        "LICENSE",
        "License",
        "NOTICE",
        "Notices",
        "COPYING",
        "LGPL",
        "ThirdParty",
        "qt_attribution",
    )
    hits: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        name = p.name.lower()
        if any(k.lower() in name for k in patterns) or name.endswith((".txt", ".md")) and "license" in name:
            hits.append(p)
    # Also known Qt paths
    for sub in (
        "PySide6/Qt6/LICENSES",
        "PySide6/Qt6/translations",
        "PySide6-6.10.1.dist-info",
        "PySide6_Addons-6.10.1.dist-info",
        "PySide6_Essentials-6.10.1.dist-info",
    ):
        d = root / sub.replace("/", "\\") if "\\" in str(root) else root / sub
        if d.is_dir():
            print(f"[{label}] dir exists: {d.relative_to(root)}")
    print(f"[{label}] license-like files: {len(hits)}")
    for p in sorted(hits)[:max_hits]:
        try:
            print(" ", p.relative_to(root))
        except ValueError:
            print(" ", p)
    if len(hits) > max_hits:
        print(f"  ... and {len(hits) - max_hits} more")


def main() -> None:
    try:
        import PySide6

        p6 = Path(PySide6.__file__).resolve().parent
        scan(p6, "site-packages PySide6")
        qt6 = p6 / "Qt6"
        if qt6.is_dir():
            lic = qt6 / "LICENSES"
            if lic.is_dir():
                print("[site-packages] Qt6/LICENSES entries:")
                for f in sorted(lic.iterdir())[:25]:
                    print(" ", f.name)
    except ImportError as e:
        print("PySide6 not installed:", e)

    dist = Path(__file__).resolve().parents[1] / "dist" / "Beni's Bandcamp Player" / "_internal"
    scan(dist, "dist _internal", max_hits=50)
    # Chromium / WebEngine specific
    for glob in ("**/LICENSE*", "**/NOTICES*", "**/ThirdPartyNotices*", "**/qtwebengine*"):
        found = list(dist.glob(glob)) if dist.is_dir() else []
        if found:
            print(f"[dist] glob {glob}: {len(found)}")
            for p in sorted(found)[:8]:
                print(" ", p.relative_to(dist))


if __name__ == "__main__":
    main()
