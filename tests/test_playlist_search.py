"""Structured playlist search (facet field filters + free-text remainder)."""

from modules.playlist import (
    playlist_entry_matches_facet_field,
    playlist_entry_matches_prepared_search,
    playlist_entry_search_text,
    playlist_search_active_filter_label,
    playlist_search_browse_list_name,
    playlist_search_format_facet_query,
    playlist_search_parse_structured_query,
    playlist_search_prepare_full_query,
    playlist_track_search_hit_matches,
)


def _entry(*, artist="", album="", year="", tags=None, display=""):
    search = {}
    if artist:
        search["artist"] = artist
    if album:
        search["album"] = album
    if year:
        search["year"] = year
    if tags is not None:
        search["tags"] = tags
    out = {"search": search}
    if display:
        out["display_text"] = display
    return out


def test_parse_structured_artist_query():
    field, value, remainder = playlist_search_parse_structured_query('artist:"City Girl" lake')
    assert field == "artist"
    assert value == "City Girl"
    assert remainder == "lake"


def test_format_facet_query_quotes_spaces():
    assert playlist_search_format_facet_query("artist", "City Girl") == 'artist:"City Girl"'


def test_artist_facet_exact_match_not_substring():
    rozen = _entry(artist="Rozen", album="Something", display="Something by Rozen")
    frozen = _entry(artist="Other", album="Frozen Dreams", display="Frozen Dreams by Other")
    assert playlist_entry_matches_facet_field(rozen, "artist", "Rozen") is True
    assert playlist_entry_matches_facet_field(frozen, "artist", "Rozen") is False


def test_artist_facet_query_excludes_frozen_album_title():
    frozen = _entry(artist="Other", album="Frozen Dreams", display="Frozen Dreams by Other")
    prep = playlist_search_prepare_full_query("artist:Rozen")
    blob = playlist_entry_search_text(frozen, display_text=frozen["display_text"])
    assert playlist_entry_matches_prepared_search(frozen, blob, prep) is False


def test_artist_facet_with_remainder_narrows_results():
    rozen_a = _entry(artist="Rozen", album="Mana Lake", display="Mana Lake by Rozen")
    rozen_b = _entry(artist="Rozen", album="Winter", display="Winter by Rozen")
    prep = playlist_search_prepare_full_query("artist:Rozen mana")
    assert playlist_entry_matches_prepared_search(
        rozen_a, playlist_entry_search_text(rozen_a), prep
    )
    assert not playlist_entry_matches_prepared_search(
        rozen_b, playlist_entry_search_text(rozen_b), prep
    )


def test_tag_facet_match():
    entry = _entry(artist="X", tags=["ambient", "electronic"])
    assert playlist_entry_matches_facet_field(entry, "tag", "ambient") is True
    assert playlist_entry_matches_facet_field(entry, "tag", "jazz") is False


def test_year_facet_match():
    entry = _entry(artist="X", year="2024")
    assert playlist_entry_matches_facet_field(entry, "year", "2024") is True
    assert playlist_entry_matches_facet_field(entry, "year", "2023") is False


def test_track_search_facet_only_shows_all_tracks_for_artist():
    entry = _entry(artist="Rozen", album="A", display="A by Rozen")
    assert playlist_track_search_hit_matches(entry, "Track One", "artist:Rozen") is True
    assert playlist_track_search_hit_matches(entry, "Track One", "artist:Other") is False


def test_free_text_search_still_uses_blob():
    entry = _entry(artist="X", album="Mana Lake", display="Mana Lake by X")
    prep = playlist_search_prepare_full_query("mana")
    blob = playlist_entry_search_text(entry)
    assert playlist_entry_matches_prepared_search(entry, blob, prep) is True


def test_album_facet_exact_match_not_track_title_substring():
    target = _entry(artist="A", album="She", display="She by A")
    other = _entry(
        artist="B",
        album="Long Days",
        display="Long Days by B",
        tags=None,
    )
    other["search"]["tracks"] = [{"title": "She Moves"}]
    prep = playlist_search_prepare_full_query("album:She")
    assert playlist_entry_matches_prepared_search(
        target, playlist_entry_search_text(target), prep
    )
    assert not playlist_entry_matches_prepared_search(
        other, playlist_entry_search_text(other), prep
    )


def test_year_facet_query_excludes_url_year_noise():
    match = _entry(artist="X", album="A", year="2024", display="A by X")
    other = _entry(artist="Y", album="B", year="2019", display="B by Y")
    prep = playlist_search_prepare_full_query("year:2024")
    assert playlist_entry_matches_prepared_search(
        match, playlist_entry_search_text(match), prep
    )
    assert not playlist_entry_matches_prepared_search(
        other, playlist_entry_search_text(other), prep
    )


def test_tag_facet_query():
    tagged = _entry(artist="X", tags=["ambient", "electronic"])
    plain = _entry(artist="Y", tags=["jazz"])
    prep = playlist_search_prepare_full_query("tag:ambient")
    assert playlist_entry_matches_prepared_search(
        tagged, playlist_entry_search_text(tagged), prep
    )
    assert not playlist_entry_matches_prepared_search(
        plain, playlist_entry_search_text(plain), prep
    )


def test_list_browse_name_quoted():
    assert playlist_search_browse_list_name('list:"My Wishlist"') == "My Wishlist"
    assert playlist_search_format_facet_query("list", "My Wishlist") == 'list:"My Wishlist"'


def test_active_filter_labels():
    assert playlist_search_active_filter_label("artist:Rozen") == "Artist · Rozen"
    assert playlist_search_active_filter_label("year:2024") == "Year · 2024"
    assert playlist_search_active_filter_label('list:"My Wishlist"') == "List · My Wishlist"
    assert playlist_search_active_filter_label("mana") is None
