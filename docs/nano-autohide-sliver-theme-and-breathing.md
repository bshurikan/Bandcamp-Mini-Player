# Nano autohide sliver: album colors and breathing

This note documents how the **autohide sliver** (the thin strip at the screen edge when nano is hidden) picks **base vs accent colors** from the album palette and why that matters for the **breathing / pulse** animation.

## Where the code lives

- **Widget:** `AutohideSliverWindow` in `modules/nano_player.py`
- **Palette helpers:** `palette_hued_accent_for_glow_hex` and `is_hex_achromatic_or_grey` in `modules/utils.py`

## What went wrong in earlier attempts

We wanted:

- **Chromatic** album themes: vivid accent toward the **center**, **dark** toward the **edges** (e.g. yellow center wash on a dark bar).
- **Grey-only** themes: **lighter** center, **darker** edges (e.g. white/light grey center on a charcoal rim).

A failed approach was effectively:

1. Paint a **full-width opaque fill** with the “center” color (e.g. yellow).
2. Put the “edge” color (e.g. black) only in a **semi-transparent gradient** on top, with `_glow` driving alpha.

**Breathing only animates `_glow` on that overlay.** The opaque base never changes. So:

- The **middle** stayed the solid yellow rectangle → looked **static**.
- The **edges** were where black’s alpha moved → looked like **only the rim breathed**.

So the bug was not “wrong stop positions” alone; it was **which pigment sat on the animated layer vs the static layer**.

## The rule that fixed it

1. **Opaque `base_fill`** = the **edge / dark** role (the rim). It is **not** modulated by `_glow`.
2. **`glow_color` overlay** = the **center / accent** role. Same horizontal gradient as before: **higher alpha at 0.5 (center)**, **lower at 0 and 1 (sides)**, both scaled by `_glow`.

Then the **accent** is what pulses most in the **middle**, which matches the intended look.

## Palette mapping (`_get_colors`)

`AutohideSliverWindow._get_colors()` returns `(base_fill, outline, glow_color)`.

### Chromatic palette

If either `accent` or `text_primary` has meaningful chroma (`is_hex_achromatic_or_grey` is false for at least one), we treat the page as chromatic:

- **`glow_color`:** `palette_hued_accent_for_glow_hex(p)` (same rule as before: hued accent, else hued `text_primary`, else accent).
- **`base_fill`:** `bg_main`. If the page background is **very light** (luminance greater than ~0.52), blend toward black with `_darken_hex(bg_main, 0.45)` so the sliver still has a **dark rim** under the accent wash.

### Grey-only palette

If both accent and text read as grey:

- Assign **`base_fill`** to the **darker** of `bg_main` and `text_primary`, and **`glow_color`** to the **lighter** (by comparing `_hex_luminance`). That yields **light center wash, dark edges** when the UI is a typical dark theme.

### Outline

The 1px dock line uses an outline derived from **`base_fill`** (lighten or darken slightly by luminance), not from the old unconditional `bg_main` rule, so it stays consistent with the visible rim.

## Animation contract (unchanged)

- `_glow` is driven by the existing timers (`_on_glow_tick`, pulse, loading, etc.).
- The glow pass still uses **one** horizontal `QLinearGradient` with the **same** alpha ratios: center `alpha = _glow`, sides `alpha = _glow * 0.5`.
- Event flash and loading glimmer continue to use **`glow_color`** so they stay aligned with the “accent” role.

## Summary

| Layer        | Role              | Animated by `_glow`? |
|-------------|-------------------|----------------------|
| `base_fill` | Dark / edge       | No (opaque)          |
| `glow_color` gradient | Accent / center | Yes (alpha)   |

Future tweaks (e.g. different darken strength on light pages) should preserve this split: **never put the primary breathing color only in the opaque full-rect fill.**
