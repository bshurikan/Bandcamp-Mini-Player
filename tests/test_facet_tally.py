"""Tests for live facet enriched-count bumps during enrich sweeps."""

from modules.playlist import PlaylistManager


def test_bump_served_facet_enriched_count_increments_stale_index(tmp_path):
    pm = PlaylistManager(base_path=tmp_path)
    scope = ("all_lists",)
    index = {
        "scope_key": scope,
        "enriched_count": 688,
        "total_count": 1341,
        "facets": {},
    }
    pm.put_stale_facet_index(scope, index)

    assert pm.bump_served_facet_enriched_count(scope, 3) is True
    stale = pm.peek_stale_facet_index(scope)
    assert stale is not None
    assert stale["enriched_count"] == 691
    assert stale["total_count"] == 1341


def test_bump_served_facet_enriched_count_caps_at_total(tmp_path):
    pm = PlaylistManager(base_path=tmp_path)
    scope = ("all_lists",)
    pm.put_stale_facet_index(
        scope,
        {"scope_key": scope, "enriched_count": 1339, "total_count": 1341, "facets": {}},
    )

    assert pm.bump_served_facet_enriched_count(scope, 10) is True
    stale = pm.peek_stale_facet_index(scope)
    assert stale["enriched_count"] == 1341


def test_bump_served_facet_enriched_count_no_index_returns_false(tmp_path):
    pm = PlaylistManager(base_path=tmp_path)
    assert pm.bump_served_facet_enriched_count(("all_lists",), 1) is False


def test_bump_served_facet_enriched_count_grow_total_after_import(tmp_path):
    pm = PlaylistManager(base_path=tmp_path)
    scope = ("all_lists",)
    pm.put_stale_facet_index(
        scope,
        {"scope_key": scope, "enriched_count": 1339, "total_count": 1341, "facets": {}},
    )

    assert pm.bump_served_facet_enriched_count(scope, 10, grow_total=True) is True
    stale = pm.peek_stale_facet_index(scope)
    assert stale["enriched_count"] == 1349
    assert stale["total_count"] == 1349
