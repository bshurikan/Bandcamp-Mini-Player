# Timer Exhaustion -> URL Queue Resume Fix

## Problem
After rapid album/track switching (often with the image viewer open), the app could enter a state where user URL navigation appeared to stop working (“can’t change URLs”), even though the UI was still active.

This happened most often after Windows/Qt timer/handle exhaustion recovery runs, which throttles/hides the loading overlay to arrest the loop.

## Root Cause
During timer/handle exhaustion recovery, the recovery path calls a “stop all load/overlay timers” routine that also stops the coalesced timer used to resume any pending queued URL:

- `_queued_url_resume_timer` (coalesced QTimer)

If a URL was queued while we were throttled/busy, stopping that timer could cancel the only mechanism that would later call:

- `_process_queued_url_if_ready()`

Result: `_pending_queued_url` could remain set, but nothing would ever trigger the queued load to start, so URL changes looked ignored.

## The Fix
Update `_recover_from_timer_exhaustion()` to restart queued URL resumption when recovery completes:

1. If `_pending_queued_url` is present
2. Compute remaining time until `_timer_exhaustion_hold_until`
3. Re-arm the existing coalesced timer (reuses the same QTimer instance):
   - `_schedule_coalesced_single_shot("_queued_url_resume_timer", remaining_ms, _process_queued_url_if_ready)`

This ensures that, after the exhaustion hold period ends, the pending queued URL gets processed and navigation unblocks.

## Code Location
- `modules/player_window.py`
  - `_recover_from_timer_exhaustion()` (restarts `_queued_url_resume_timer` when `_pending_queued_url` exists)
  - `_queue_url_request()` / `_process_queued_url_if_ready()` (the queue + resume flow this recovery restores)

## How to Verify
1. Start the player.
2. Rapidly switch URLs (next/prev album, playlist clicks), ideally while the image viewer is open.
3. When the “can’t change URLs” state would previously occur:
   - URL navigation should recover automatically once the exhaustion hold finishes.
   - You should see queued navigation eventually progress (via the usual load/page-loaded sequence).

If you still reproduce it, the next useful log lines to capture are around when URL switching stops and the subsequent timer/overlay recovery runs.

