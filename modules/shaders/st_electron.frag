// Electron — https://www.shadertoy.com/view/3tlXWS
// CRT-style electron beam trail only (grid background omitted for IV overlay).
// Sized to the cover rect so windowed + fullscreen share the same edge reach.
// Beam math stays in ~125-unit space (original soft/falloff) so we don't flood.

#define EL_FALLOFF_START 1.35
#define EL_DECAY 2.0
#define EL_SOFT 2.8
#define EL_GLOW_SOFT 36.0
#define EL_GLOW_AMT 0.55
#define EL_GAIN 1.5
#define EL_REACH 0.90
#define EL_SPACE 125.0

float el_sRGB(float x) {
    if (x <= 0.00031308) {
        return 12.92 * x;
    }
    return 1.055 * pow(x, 1.0 / 2.4) - 0.055;
}

float el_electron_beam(vec2 pix, float t, float now) {
    float beam_x = cos(t * 1.0) * EL_REACH * EL_SPACE;
    float beam_y = sin(t * 10.0 / 9.0) * EL_REACH * EL_SPACE;
    float dist = distance(pix, vec2(beam_x, beam_y));
    float age = now - t;
    float power = pow(1.0 - (min(age, EL_DECAY) / EL_DECAY), 0.65);
    float falloff = power * EL_FALLOFF_START;
    float core = min(power, power * (falloff * falloff) / (dist * dist + EL_SOFT));
    // Wider, dimmer halo in the same ~125-unit space (won't flood like ±1 coords).
    float glow = power * EL_GLOW_AMT * (falloff * falloff) / (dist * dist + EL_GLOW_SOFT);
    return core + glow;
}

void main() {
    vec2 uv = screenUv();
    vec2 coverC = uCoverRect.xy + uCoverRect.zw * 0.5;
    vec2 coverHalf = max(uCoverRect.zw * 0.5, vec2(1e-4));
    // Map cover ±1 → original beam units so thickness/soft stay sane.
    vec2 pix = ((uv - coverC) / coverHalf) * EL_SPACE;

    float now = iTime * playAmt();
    float beam = 0.0;
    float t = 0.0;
    for (int i = 0; i < 160; i++) {
        beam += el_electron_beam(pix, now - t, now);
        t += 0.0125;
    }

    float hot = beam * EL_GAIN;
    vec3 beam_col = vec3(el_sRGB(hot * 0.25), el_sRGB(hot), el_sRGB(hot));
    float a = clamp(max(beam_col.r, max(beam_col.g, beam_col.b)), 0.0, 1.0);
    a *= 0.88 + 0.28 * energyAmt();
    outputEffect(beam_col, a, uv);
}
