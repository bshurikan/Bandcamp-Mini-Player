# Particle and Visualizations Customization Plan

Ideas for future options. Current implementation is sufficient for now; this document is for reference when considering enhancements.

---

## What We Have Now

- **Particle types**: None, Snow, Rain, Stars, Fireflies, Embers, Bubbles, Sparkles, Confetti
- **Particle speed**: One-line slider (20–100 → 0.4×–2.0×), compact row in the particle menu
- **Base visualizations**: Progress ring, spectrum, radial, waveform, VU, etc. (separate from particles)
- **Image viewer**: Fullscreen player with visualization overlay; 50 FPS; WASAPI loopback for audio-reactive viz (Windows)

---

## Future Options to Consider

### High impact, straightforward

1. **Density / amount**
   - Slider (e.g. Low / Medium / High) that scales:
     - Spawn rate (how often new particles appear)
     - Max particle count per effect
   - Lets users choose “light dusting” vs “heavy storm” (e.g. snow/rain) or fewer vs more fireflies/embers.

2. **Particle size**
   - Slider (e.g. 0.5×–1.5×) that multiplies the size of all particles.
   - Same effects, but finer/coarser look without changing count or speed.

3. **Opacity**
   - Slider or Low / Medium / High for global particle alpha.
   - Lets users keep effects visible but less distracting, or make them more prominent.

### Nice to have

4. **Audio reactivity strength**
   - For effects that already react to music (e.g. embers, spawn rates): Off / Subtle / Strong.
   - Lets users tone down or boost how much particles respond to the track.

5. **Wind / direction**
   - For rain, snow, confetti: control for fall angle or “wind strength.”
   - Some logic (e.g. rain angle) may already exist in code; expose as one slider or simple options.

### Possible later

6. **Color mode**
   - Options such as: default palette vs more muted/monochrome, or “match album art” (would require cover-art sampling).
   - More implementation work but very visible.

---

## Implementation notes

- **UI**: Follow the same pattern as the particle speed row (one compact row per option: label + slider + value), similar to the track-change notification duration slider.
- **Settings**: Store in `settings` (e.g. `image_viewer_particle_density`, `image_viewer_particle_size`, etc.) and read in the particle update path in `update_visualization()`.
- **Defaults**: Keep current behavior as the default (e.g. “medium” density, 1.0× size, full opacity) so existing users see no change until they adjust options.

---

*Created for future reference; no changes to the app required for now.*
