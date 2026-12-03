# Memory governance strategy (Qt WebEngine)

This doc is the **action plan** for keeping Bandcamp Player’s memory usage from growing without bound during long sessions.

It complements:
- `MEMORY.md` (why it grows; why reload helps)
- `MEMORY_NEXT_STEPS.md` (backlog / ideas)

---

## What we’re optimizing for

- **Keep long sessions stable** (avoid runaway multi‑GB growth).
- **Preserve good UX** (avoid surprise reloads while music is playing).
- **Prefer low-risk levers first** (Qt-supported APIs and settings) before invasive JS hacks or architecture changes.

---

## Key reality: “cap JS heap” ≠ “cap process RAM”

`--js-flags=--max-old-space-size=N` caps only a portion of V8’s heap. Task Manager RSS can still grow from:
- Blink/layout/compositor allocations
- decoded images + media buffers
- in-memory caches
- allocator retention (memory freed internally but not returned to the OS)

So the strategy must include **document teardown** (reload / navigation) and **cache discipline**.

---

## Observed behavior (useful signal)

- Memory can rise steadily even on a mostly “single album” session.
- A **URL change** can cause an immediate **drop** (e.g. 4 GB → ~1.8 GB). That suggests a meaningful portion is tied to the *current document / media pipeline* and gets freed when the page is replaced.

This points to: **be more intentional about teardown moments** and **be more aggressive with cache clearing when it’s safe**.

---

## Levers we can control (ranked)

### 1) User-facing reclaim policies (most reliable)

These don’t “prevent growth”, but they **bound it** in practice.

- **On pause, after N minutes**: clear cache + reload (or reload only)
  - Best UX: user is idle anyway
  - Opt-in (Advanced)
- **High-memory nudge**: when memory crosses a threshold, offer “Free memory (reload)”
  - No automatic disruption
- **Scheduled reclaim (opt-in)**: every X hours, prompt to reload

### 2) Cache discipline (helps prevent some growth)

Qt-supported knobs:
- **HTTP cache type**: Disk / Memory / NoCache (Qt enum)
- **HTTP cache maximum size** (bytes)
- **Clear HTTP cache on navigation** (e.g. after each album change)

Notes:
- Capping disk HTTP cache helps correctness + prevents corruption/bloat.
- Clearing HTTP cache may reduce some in-memory retention but is not guaranteed to shrink RSS without a reload.

### 3) Reduce prefetch / buffering (higher risk, empirical)

Possible, but fragile because it depends on Bandcamp’s internal JS/HTML:
- disable `preload` / `prefetch`
- attempt to force audio elements to not preload
- remove/disable “next track” warmups

This can break playback if Bandcamp changes internals. Treat as experimental.

### 4) Architectural hard cap (largest effort)

If we ever need a true RSS cap:
- run the WebEngine in a helper process that can be restarted on demand

This is significant engineering and not the first step.

---

## Step-by-step implementation plan (do one at a time)

### Step A — Make cache controls explicit + configurable (low risk)

Add Advanced settings:
- **HTTP cache mode**: Disk (default) / NoCache (experimental)
- **HTTP cache cap (MB)**: default 100 MB, allow smaller

Add logging at startup:
- what cache mode is selected
- what cap is applied

**How we’ll test**
- Run 20–30 minutes on a single album with cache mode Disk vs NoCache.
- Compare RSS growth slope (Task Manager totals) and any playback regressions.

### Step B — Clear HTTP cache aggressively on URL change (safe-ish)

Add Advanced setting:
- **Clear HTTP cache on album change** (default Off)

Implementation idea:
- On `urlChanged` (or after a successful `loadFinished=True` for a Bandcamp album URL), call `profile.clearHttpCache()` (and fan profile).

**How we’ll test**
- Repeat “album switch loop” test (10–20 URL changes) and watch whether peaks are lower and whether drops are faster.

### Step C — Idle pause reclaim (best UX for bounding growth)

Add Advanced setting:
- **After pause for N minutes**: Free memory (reload)

Implementation idea:
- When paused becomes true, start a timer.
- If still paused after N minutes, run the existing “clear cache + reload current URL” path.

**How we’ll test**
- Pause playback and confirm it reloads only after N minutes.
- Ensure it never reloads while playing.

---

## Notes / constraints

- Qt WebEngine memory is not always returned to the OS even after freeing internal objects (allocator retention).
- Reloading the page is the most reliable “reset” without exiting the app.
- Anything that changes WebEngine startup or profile settings may require a restart.

