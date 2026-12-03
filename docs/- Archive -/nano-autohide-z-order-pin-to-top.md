# Nano autohide: Z-order vs pin-to-top (Windows)

## Symptom

With **nano autohide** enabled and **pin to top** (`nano_always_on_top`) on:

- The **edge sliver** (and hover hotspot) can appear correctly above other windows.
- After **revealing** the full nano panel from autohide, the panel sometimes appears **under** another application’s window until you **click** the nano player. After that click, the nano comes forward as expected.

This is easy to confuse with “pin to top not working,” but the pin setting is usually still applied.

## Why it happens (Windows + Qt)

1. **`Qt.WindowStaysOnTopHint`** maps to a **topmost** window on Windows. That does **not** guarantee “always above every other window on the screen in every frame.” Other topmost windows, the **DWM**, and **which process last had foreground** still affect stacking order among eligible windows.

2. **Activation fixes it** because clicking the nano sends **activation** (`WM_ACTIVATE`) to that window, which forces the system to bring it forward in the topmost stack. That matches “I can reach it without minimizing the other app, then after clicking it’s on top.”

3. **Asymmetry in the code** (before the fix):  
   - The **sliver** `show_sliver()` path explicitly calls **`raise_()`** on the sliver or nano so stacking is updated when the strip appears (see comment in `nano_player.py`: sliver has `StaysOnTop`; raise after show).  
   - The **autohide reveal** path (`_run_autohide_reveal`) called **`show()`** on the nano but **did not** call **`raise_()`** on the nano window itself. The hover area also **`raise_()`**s itself when the hotspot is shown.  
   So the **strip/hotspot** were explicitly raised; the **full panel** was not.

## Mitigation (implemented)

When **`nano_always_on_top`** is true:

- **`raise_()`** is called on the nano window immediately after **`show()`** in **`_run_autohide_reveal`**.  
- **`raise_()`** is called again at the end of **`_apply_autohide_reveal_after_move()`** (after the window is back on-screen / reveal bookkeeping).

`raise_()` is intended to **reassert Z-order** without stealing keyboard focus (we do **not** call `activateWindow()` on reveal).

**Location:** `modules/nano_player.py` — search for `_run_autohide_reveal` and `_apply_autohide_reveal_after_move`.

## If the issue persists

- **Another always-on-top app** (e.g. another tool using topmost) can still compete; two topmost clients can fight for order.  
- **Fullscreen exclusive apps** or **elevated** windows can stack above normal topmost windows.  
- If needed, a future step could be a **Win32** `SetWindowPos(..., HWND_TOPMOST)` refresh (only when pin is on and only after careful testing), at the cost of more platform-specific code.

## Related docs

- `docs/nano-autohide-sliver-theme-and-breathing.md` — sliver / autohide UX  
- `docs/rapid-url-switch-timer-handles.md`, `docs/TIMER_BUDGET.md` — timer discipline elsewhere in the app  
