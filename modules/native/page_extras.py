"""Artist bio and "supported by" sections parsed from a Bandcamp release page (no browser).

Produces the same shapes the player page JS used to return:
- ``artist_bio_from_html`` -> {bioImageUrl, bandName, location, bioText, links[], shows[]}
- ``supporters_html_from_html`` -> innerHTML of the supporters block
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Optional

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class _Node:
    __slots__ = ("tag", "attrs", "parent", "children", "start", "inner_start", "inner_end", "text_parts")

    def __init__(self, tag: str, attrs: dict, parent: Optional["_Node"], start: int, inner_start: int) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_Node] = []
        self.start = start
        self.inner_start = inner_start
        self.inner_end = inner_start
        self.text_parts: list[str] = []

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def iter(self):
        for child in self.children:
            yield child
            yield from child.iter()

    def find(self, tag: str = "", id_: str = "", classes: tuple[str, ...] = ()) -> Optional["_Node"]:
        return next(self.find_all(tag, id_, classes), None)

    def find_all(self, tag: str = "", id_: str = "", classes: tuple[str, ...] = ()):
        for node in self.iter():
            if tag and node.tag != tag:
                continue
            if id_ and node.attrs.get("id") != id_:
                continue
            if classes and not set(classes) <= node.classes:
                continue
            yield node

    def text(self) -> str:
        parts = list(self.text_parts)
        for child in self.iter():
            parts.extend(child.text_parts)
        return " ".join(" ".join(parts).split())


class _TreeBuilder(HTMLParser):
    def __init__(self, source: str) -> None:
        super().__init__(convert_charrefs=True)
        self.source = source
        line_starts = [0]
        for i, ch in enumerate(source):
            if ch == "\n":
                line_starts.append(i + 1)
        self._line_starts = line_starts
        self.root = _Node("#root", {}, None, 0, 0)
        self._stack = [self.root]

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._line_starts[line - 1] + col

    def handle_starttag(self, tag, attrs):
        start = self._offset()
        raw = self.get_starttag_text() or ""
        parent = self._stack[-1]
        node = _Node(tag, {k: (v or "") for k, v in attrs}, parent, start, start + len(raw))
        parent.children.append(node)
        if tag not in _VOID:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        start = self._offset()
        raw = self.get_starttag_text() or ""
        parent = self._stack[-1]
        parent.children.append(_Node(tag, {k: (v or "") for k, v in attrs}, parent, start, start + len(raw)))

    def handle_endtag(self, tag):
        for depth in range(len(self._stack) - 1, 0, -1):
            if self._stack[depth].tag == tag:
                end = self._offset()
                for node in self._stack[depth:]:
                    node.inner_end = end
                del self._stack[depth:]
                return

    def handle_data(self, data):
        self._stack[-1].text_parts.append(data)


def _section(html_text: str, marker: str) -> Optional[_Node]:
    """Parse only the markup around ``marker`` (the whole page would be ~10x slower)."""
    idx = html_text.find(marker)
    if idx < 0:
        return None
    start = html_text.rfind("<", 0, idx)
    if start < 0:
        return None
    chunk = html_text[start:start + 60000]
    builder = _TreeBuilder(chunk)
    try:
        builder.feed(chunk)
    except Exception:
        return None
    node = builder.root.children[0] if builder.root.children else None
    if node is None:
        return None
    node.attrs["__source__"] = chunk
    return node


def _inner_html(node: _Node, top: _Node) -> str:
    return top.attrs["__source__"][node.inner_start:node.inner_end].strip()


def _abs_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://bandcamp.com" + url
    return url


def artist_bio_from_html(html_text: str) -> Optional[dict]:
    top = _section(html_text or "", 'id="bio-container"') or _section(html_text or "", 'id="artist-profile"')
    if top is None:
        return None
    out: dict = {"bioImageUrl": "", "bandName": "", "location": "", "bioText": "", "links": [], "shows": []}

    pic = top.find(classes=("artists-bio-pic",))
    img = pic.find("img") if pic else None
    if img is not None:
        out["bioImageUrl"] = _abs_url(img.attrs.get("src") or img.attrs.get("data-src") or "")

    name_loc = top.find(id_="band-name-location")
    if name_loc is not None:
        title = name_loc.find(classes=("title",))
        loc = name_loc.find(classes=("location",))
        out["bandName"] = title.text() if title else ""
        out["location"] = loc.text() if loc else ""
    else:
        name = top.find("h3", classes=("name",))
        loc = top.find("span", classes=("location",))
        out["bandName"] = name.text() if name else ""
        out["location"] = loc.text() if loc else ""

    bio = top.find(id_="bio-text") or top.find(classes=("bio",))
    if bio is not None:
        # Desktop truncates long bios behind a trailing "... more" link; the full text is already in the markup.
        more = bio.find(classes=("peekaboo-link",))
        end = more.start if more is not None else bio.inner_end
        out["bioText"] = top.attrs["__source__"][bio.inner_start:end].strip()

    links = top.find(id_="band-links") or top.find(classes=("links",))
    if links is not None:
        for a in links.find_all("a"):
            href = _abs_url(a.attrs.get("href") or "")
            if href:
                out["links"].append({"href": href, "text": a.text()})

    shows = top.find(id_="showography")
    if shows is not None:
        for li in shows.find_all("li"):
            date = li.find(classes=("showDate",)) or li.find(classes=("show-date",))
            venue = li.find("a")
            loc = li.find(classes=("showLoc",)) or li.find(classes=("show-location",))
            out["shows"].append({
                "date": date.text() if date else "",
                "venueHref": _abs_url(venue.attrs.get("href") or "") if venue else "",
                "venueText": venue.text() if venue else "",
                "location": loc.text() if loc else "",
            })

    if not (out["bandName"] or out["bioText"] or out["links"] or out["shows"]):
        return None
    return out


def supporters_html_from_html(html_text: str) -> Optional[str]:
    for marker in ('id="supporters"', 'class="collected-by tralbum collectors"', 'class="collected-by collectors"'):
        top = _section(html_text or "", marker)
        if top is not None:
            inner = top.attrs["__source__"][top.inner_start:top.inner_end].strip()
            return inner or None
    return None
