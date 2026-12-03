# WASAPI Visualization – How It Works & Why Device Switching Failed

## How WASAPI loopback works

1. **Per-device, not “system sound”**  
   WASAPI loopback captures from a **specific rendering (playback) endpoint**. You:
   - Get an `IMMDevice` for that endpoint (e.g. “Speakers”, “Headphones”).
   - Open a **loopback** capture stream on that device (`AUDCLNT_STREAMFLAGS_LOOPBACK`).
   - Read the mixed output that is being sent to that device.

   There is no API that means “capture whatever is playing on the current output” in the abstract. You always choose a device; the “current” device is whatever Windows reports as the default at the moment you ask.

2. **Default device is a Windows concept**  
   Windows has a **current default playback device** (user can change it in Sound settings or via the tray). That default can change at any time. To capture “what the user is hearing now”, we must capture from whatever device is **currently** default, not from a device we chose at startup.

3. **PortAudio (and thus PyAudioWPatch) caches the default**  
   From [PortAudio issue #615](https://github.com/PortAudio/portaudio/issues/615):
   - Device list and **default device** are set at **initialization** (`Pa_Initialize`).
   - `Pa_GetDefaultOutputDevice()` (and PyAudioWPatch’s `get_default_wasapi_loopback()`) return that **cached** default.
   - If the user changes the default device in Windows **after** our process started, PortAudio still returns the **old** default. The cache does not refresh.

   So when we:
   - Re-check every 1s and call `get_default_wasapi_loopback()` on a new `PyAudio()` instance, we are still reading from PortAudio’s cached default, which never changes. That’s why “recheck and reconnect” had no effect.

## Why “universal” is limited

- **WASAPI is not “one stream for all devices”**  
  There is no single loopback that automatically follows “the device that is playing”. We must:
  - Decide which device to capture from (we want the **current default**).
  - Open a loopback stream on that device.
  - When the default changes, **close that stream and open a new one** on the new default.

- **To follow the current default we must ask Windows, not PortAudio**  
  We need the **current** default playback device from Windows (e.g. via COM: `IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender)`), then **match** that to a PyAudioWPatch loopback device (e.g. by name) and use that device’s **index** to open the stream. Then our “recheck” logic can:
  - Ask Windows again for the current default (e.g. friendly name or ID).
  - If it changed, stop the old stream and start a new one using the new default’s loopback device index.

## Different approaches

| Approach | Pros | Cons |
|---------|------|------|
| **PortAudio default only** (current) | No extra deps, simple | Default is cached at init; device switching has no effect. |
| **Query Windows for current default, then match to PyAudioWPatch** | Follows real default; works when user switches device | Need Windows API (e.g. COM/ctypes or pycaw); match by name or ID to loopback list. |
| **Application loopback (Windows 10 20348+)** | Can capture without tying to a single endpoint | Newer API, more complex, app-scoped; overkill for “default device” viz. |
| **Web Audio** (removed) | Tied to page’s `<audio>`; no device choice | Broke playback on URL load; we dropped it for reliability. |

## Recommended approach: “Current default” via Windows + PyAudioWPatch

1. **Get current default playback device from Windows**  
   Use COM (e.g. `IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia)`) to get the device that is **currently** default. From that, get a **friendly name** (or device ID).  
   E.g. with **pycaw**: `AudioUtilities.GetSpeakers().FriendlyName` (optional dependency).

2. **Match to a PyAudioWPatch loopback device**  
   PyAudioWPatch exposes `get_loopback_device_info_generator()`. Loopback device names typically look like `"Speakers (Realtek) [Loopback]"` – i.e. they **contain** the output device’s name. So:
   - Get current default **name** from Windows.
   - Iterate `get_loopback_device_info_generator()` and pick the loopback whose `name` contains that default name (same logic as the official PyAudioWPatch example, but using the **current** default name from Windows instead of PortAudio’s cached default).

3. **Use that device index to open the stream**  
   Open the WASAPI loopback stream with `input_device_index=matched_loopback["index"]`.

4. **When rechecking (e.g. every 1s)**  
   Get current default name from Windows again. If it is **different** from the device we’re currently capturing from, stop the stream and start a new one with the newly matched loopback index.

This keeps using WASAPI (no playback interference) but makes visualization track the **actual current default device** instead of the cached one, so switching devices works.

## References

- [Microsoft: Loopback Recording](https://learn.microsoft.com/en-us/windows/win32/coreaudio/loopback-recording)
- [PortAudio issue #615 – Sense Default Device Change](https://github.com/PortAudio/portaudio/issues/615)
- [PyAudioWPatch example – pawp_record_wasapi_loopback.py](https://github.com/s0d3s/PyAudioWPatch/blob/master/examples/pawp_record_wasapi_loopback.py) (matches default output name to loopback by name)
- [pycaw – Get default speaker / FriendlyName](https://andremiras.github.io/pycaw/) (optional: get current default from Windows in Python)
