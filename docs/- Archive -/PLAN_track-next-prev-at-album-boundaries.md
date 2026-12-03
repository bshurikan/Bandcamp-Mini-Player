# PLAN: Track next/prev at first/last track (album boundary behavior)

**Status:** Planning / discussion only — **no implementation decided.**  
**Purpose:** Preserve tester feedback and product tradeoffs for a possible future change.

## Background

On a normal **album** listening page, **Next track** and **Previous track** currently follow **Bandcamp’s in-page player** behavior (the app clicks Bandcamp’s next/prev or calls equivalent player APIs). That typically means **wrap within the album**: from the **first** track, “previous” goes to the **last** track of the same album; from the **last** track, “next” goes to the **first** track of the same album.

A **tester** suggested instead:

- On the **first** track, **Previous track** should go to the **previous album** (presumably last track of that album, or first—needs spec if ever built).
- On the **last** track, **Next track** should go to the **next album** (presumably first track of that album).

The app already exposes **Previous album** / **Next album** (and shortcuts), which achieve cross-album navigation explicitly.

## Goals (if this were implemented later)

- [ ] Decide whether **track** controls should ever **cross album boundaries** by default, optionally, or never.
- [ ] Align behavior with **repeat modes** (off / album / track) and **shuffle modes** (especially shuffle tracks).
- [ ] Avoid surprising users who expect **Bandcamp-parity** for track buttons.
- [ ] Document keyboard and nano/player widget paths so all entry points stay consistent.

## Current technical reference

- **Default album pages:** `PlayerWindow._trigger_next_track` / `_trigger_previous_track` in `modules/player_window.py` — after shuffle-tracks and single-track branches, behavior is delegated to Bandcamp UI / `player.next()`-style hooks.
- **Shuffle tracks (mode 1):** Custom paths (e.g. `_try_trigger_next_track_shuffle_tracks_mode`, audio monitoring JS) — end-of-shuffled-list already interacts with repeat and **next album** in some cases; any boundary change must be reconciled with that logic.
- **Single-track URLs:** Python already branches on repeat and continuous playback before falling back to JS.

## Product tradeoffs

| Consideration | Notes |
|----------------|--------|
| **Bandcamp parity** | Wrapping within the album matches the embedded site; changing defaults diverges from “same controls as web.” |
| **Mental model: “track” scope** | In-album ring = “I’m moving within this release.” Cross-album = “I’m moving in a global queue” (closer to some streaming apps). |
| **Dedicated album controls** | Cross-album navigation exists today; issue may be discoverability or muscle memory, not capability. |
| **Repeat album / repeat track** | Crossing albums on track prev/next can fight “loop this album” expectations; needs explicit rules per repeat mode. |
| **Accidental navigation** | Album loads are heavier than skipping to another track on the same page (network, context). |
| **Shuffle tracks** | First-track “previous” in a shuffled order is already non-trivial; must not regress end-of-list → album behavior. |

## Options (future design space)

1. **No change (default stays Bandcamp-aligned)**  
   Rely on album buttons / shortcuts; improve docs or tooltips if confusion persists.

2. **Optional setting**  
   e.g. “Track next/prev can move to adjacent album at boundaries” (off by default).

3. **Gated by continuous playback or repeat off**  
   Only allow cross-album on track buttons when it matches a “playlist queue” listening session (define precisely).

4. **Two-step / smart previous (common pattern)**  
   On first track: first press **restart** (or seek to 0), second press **previous album**—reduces accidental album jumps; still requires spec for “next” on last track.

5. **Unified play queue model (large)**  
   If the product later treats the playlist as a single ordered queue everywhere, track prev/next at boundaries naturally follow the queue—would subsume this PLAN.

## Recommendation (as of planning doc)

Treat as **preference / optional enhancement**, not a defect, unless repeated user feedback shows confusion outweighs Bandcamp parity. If implemented, prefer an **opt-in setting** or **clear mode gate** rather than changing global defaults without migration notes.

## Related docs

- `README.md` — shuffle/repeat overview.
- `docs/shuffle-album-and-super-shuffle-session-history.md` — album next/prev session history (orthogonal: album **buttons**, not track wrap).

## Open questions (for a future design pass)

- Should “previous album” from first track land on **last track** of prior album (common) or **first** (resume / “start of album”)?
- Interaction with **last played track per URL** on user-initiated vs automatic loads.
- Whether nano / image viewer / detached contexts must share one policy.
