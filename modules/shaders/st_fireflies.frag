// Firefly simulation — shadertoy.com/view/DsGGWD · overlay (swarming glow)

#define ST_FLIES 42

vec2 st_fly_pos(float id, float t) {
    vec2 seed = vec2(hash21(vec2(id, 1.7)), hash21(vec2(id, 4.2)));
    vec2 base = seed;
    float spd = mix(0.35, 0.9, hash21(vec2(id, 9.1)));
    base.x += 0.08 * sin(t * spd + id * 1.73) + 0.04 * sin(t * spd * 2.1 + id * 0.41);
    base.y += 0.07 * cos(t * spd * 0.85 + id * 2.11) + 0.03 * sin(t * spd * 1.6 + id * 1.9);
    return clamp(base, 0.04, 0.96);
}

void main() {
    vec2 uv = screenUv();
    float t = iTime * playAmt();
    vec3 col = vec3(0.0);
    float alpha = 0.0;

    for (int i = 0; i < ST_FLIES; i++) {
        float fi = float(i);
        vec2 pos = st_fly_pos(fi, t);
        float d = length(uv - pos);
        float pulse = 0.35 + 0.65 * pow(0.5 + 0.5 * sin(t * mix(1.2, 3.8, hash21(vec2(fi, 3.3))) + fi * 2.1), 2.0);
        float core = exp(-d * d * 9000.0);
        float halo = exp(-d * d * 1200.0) * 0.35;
        float glow = (core + halo) * pulse;

        vec3 flyCol = mix(vec3(0.85, 1.0, 0.45), vec3(0.55, 0.95, 0.35), hash21(vec2(fi, 7.7)));
        col += flyCol * glow;
        alpha = max(alpha, glow * 0.85);
    }

    col *= 0.55 + energyAmt() * 0.25;
    alpha = clamp(alpha * (0.7 + energyAmt() * 0.25), 0.0, 0.92);
    outputEffect(col, alpha, uv);
}
