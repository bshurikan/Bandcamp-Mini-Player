#!/usr/bin/env python3
"""
One-off research: fetch the same Bandcamp album page with desktop vs mobile UA
and compare response size and presence of key DOM/HTML markers.
Run from repo root: python "Bandcamp Player/bandcamp_desktop_vs_mobile_research.py"
"""
import urllib.request
import sys

# Use a real album URL (Bandcamp's own featured or a stable artist)
TEST_ALBUM_URL = "https://genagenagena.bandcamp.com/album/the-pleasure-is-yours"

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0 Mobile/15E148 Safari/604.1"
)

# Markers we care about (in initial HTML; JS may add more)
MARKERS = {
    "Player / layout": [
        "tralbum-art-carousel",
        "p-tralbum-page",
        "pgBd",
        "play_status",  # desktop track row state
        "playable",    # mobile track class
        "data-bind",
    ],
    "Metadata": [
        "tralbum-name",
        "tralbum-artist",
    ],
    "Follow / wishlist (desktop)": [
        "follow-unfollow",
        "collect-item",
        "logged-in-nav",
        "profile-avatar",
    ],
    "Album theme (desktop only)": [
        "custom-design-rules-style",
        "data-design",
    ],
}


def fetch(url, user_agent, max_bytes=600 * 1024):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read(max_bytes).decode("utf-8", errors="replace")


def count_markers(html, markers):
    return {m: (m in html) for m in markers}


def main():
    print("Bandcamp desktop vs mobile – album page research")
    print("=" * 60)
    print(f"URL: {TEST_ALBUM_URL}\n")

    try:
        html_desktop = fetch(TEST_ALBUM_URL, DESKTOP_UA)
        html_mobile = fetch(TEST_ALBUM_URL, MOBILE_UA)
    except Exception as e:
        print(f"Fetch error: {e}")
        sys.exit(1)

    size_d = len(html_desktop)
    size_m = len(html_mobile)
    print(f"Response size (first ~600KB):  Desktop = {size_d:,} bytes   Mobile = {size_m:,} bytes")
    print(f"  → Desktop is {size_d - size_m:+,} bytes vs mobile\n")

    all_markers = [m for group in MARKERS.values() for m in group]
    found_d = count_markers(html_desktop, all_markers)
    found_m = count_markers(html_mobile, all_markers)

    print("Markers present in HTML:")
    print("-" * 60)
    for group_name, markers in MARKERS.items():
        print(f"\n  {group_name}:")
        for m in markers:
            d = "yes" if found_d.get(m) else "no"
            mo = "yes" if found_m.get(m) else "no"
            same = " (same)" if found_d.get(m) == found_m.get(m) else ""
            print(f"    {m:35}  desktop: {d:3}  mobile: {mo:3}{same}")

    print("\n" + "=" * 60)
    print("Summary (for our app):")
    print("  • Album themes: only desktop has custom-design-rules-style / data-design → keep desktop fetch for theme.")
    print("  • Follow/wishlist: desktop selectors (follow-unfollow, collect-item) – check which version has them.")
    print("  • Player/metadata: both may share tralbum structure; mobile may add playable/data-bind.")
    print("  • Run the app and compare load time / reliability with desktop vs mobile player UA if needed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
