"""IV canvas-offload manual hover helpers (shared by chrome buttons and playlist rows)."""


def apply_iv_manual_list_hover(vw, row: int, is_hovered: bool) -> bool:
    """Merge Qt item-view hover with geometry-based IV manual row tracking."""
    if is_hovered:
        return True
    if vw is None:
        return False
    try:
        manual_row = getattr(vw, "_iv_manual_hover_row", None)
        if manual_row is None:
            return False
        if int(manual_row) >= 0 and int(manual_row) == int(row):
            return True
    except Exception:
        pass
    return False
