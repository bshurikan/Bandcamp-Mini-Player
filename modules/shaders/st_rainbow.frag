// Rainbow wash — palette adapted from https://www.shadertoy.com/view/wtdSR8
// Low-res multiply tint over native full-res cover (art stays sharp).

void main() {
    vec2 uv = screenUv();
    float t = iTime * playAmt() * 3.0;
    float b = 0.55 + 0.45 * sin(uv.y * 3.14159265 + t * 0.18);
    vec3 rainbow = (0.5 + 0.5 * cos((b + t) + uv.xyx * 2.0 + vec3(0.0, 2.0, 4.0)))
        * (0.85 + b * 0.35);
    float strength = 0.5 + 0.2 * energyAmt();
    // Multiply factor ≈ mix(base, base*rainbow*1.4, strength) / base
    vec3 factor = mix(vec3(1.0), rainbow * 1.4, strength);
    factor = mix(factor, max(factor, rainbow), 0.1 * strength);
    outputLayer(clamp(factor, 0.0, 1.5), 1.0);
}
