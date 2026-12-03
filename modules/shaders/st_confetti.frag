// Confetti — shadertoy.com/view/ltjGzW · classic-inspired overlay

#define ST_PIECES 128
#define ST_PALETTE_SIZE 6

vec2 st_rot2(vec2 p, float a) {
    float s = sin(a);
    float c = cos(a);
    return mat2(c, -s, s, c) * p;
}

vec3 st_palette_color(float idx) {
    int i = int(mod(floor(idx), float(ST_PALETTE_SIZE)));
    if (i == 0) return vec3(1.0, 0.275, 0.275);
    if (i == 1) return vec3(1.0, 0.784, 0.0);
    if (i == 2) return vec3(0.314, 0.784, 0.471);
    if (i == 3) return vec3(0.290, 0.565, 0.886);
    if (i == 4) return vec3(0.745, 0.353, 1.0);
    return vec3(1.0, 0.471, 0.0);
}

vec3 st_confetti_color(vec2 pid) {
    float pick = hash21(pid * 1.91 + 0.17);
    return st_palette_color(floor(pick * float(ST_PALETTE_SIZE)));
}

// Rounded square like classic drawRoundedRect(radius ~2 on ~6px piece).
float st_rounded_square(vec2 p, float half, float corner) {
    vec2 q = abs(p) - vec2(half - corner);
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - corner;
}

void main() {
    vec2 uv = screenUv();
    vec2 px = screenPx();
    float t = iTime * playAmt();
    vec3 col = vec3(0.0);
    float alpha = 0.0;

    for (int i = 0; i < ST_PIECES; i++) {
        float fi = float(i);
        float seed = hash21(vec2(fi, fi * 1.71));
        float seed2 = hash21(vec2(fi * 2.3, fi * 0.91));
        float seed3 = hash21(vec2(fi * 5.7, fi * 0.33));

        // Faster fall than classic, still smooth.
        float speed = mix(78.0, 168.0, seed) * mix(0.94, 1.08, seed3);
        float size = mix(0.0065, 0.0145, seed2);
        float aspect = mix(0.88, 1.12, hash21(vec2(fi, seed)));
        float pieceH = size * iResolution.y;
        float pieceW = pieceH * aspect;

        // Spawn spread across width including off-screen edges.
        float x0 = mix(-24.0, iResolution.x + 24.0, seed);
        float fallSpan = iResolution.y + pieceH * 3.0;
        float progress = fract(t * speed / fallSpan + seed2 * 1.37 + seed3 * 0.61);
        float y = mix(-pieceH * 2.5, iResolution.y + pieceH * 1.5, progress);

        // Classic: constant vx + gentle random sway (not sinusoidal reel).
        float vx = mix(-54.0, 54.0, seed3);
        float swayA = mix(8.0, 22.0, seed2);
        float swayF = mix(0.35, 0.85, hash21(vec2(fi, 8.2)));
        float x = x0 + vx * t + sin(t * swayF + fi * 2.17) * swayA;

        vec2 delta = px - vec2(x, y);
        float spin = mix(-4.5, 4.5, seed);
        float angle = t * spin + fi * 0.19;
        delta = st_rot2(delta, -angle);
        vec2 local = delta / vec2(pieceW, pieceH);

        float half = 0.49;
        float corner = 0.14;
        float d = st_rounded_square(local, half, corner);
        float edge = max(fwidth(d) * 0.65, 0.035);
        float inside = 1.0 - smoothstep(0.0, edge, d);
        if (inside < 0.02) {
            continue;
        }

        vec3 piece = st_confetti_color(vec2(fi, fi * 1.71 + seed2 * 17.0));
        col += piece * inside * 1.25;
        alpha = min(0.98, alpha + inside * 0.72);
    }

    col = min(col * (1.2 + energyAmt() * 0.15), vec3(1.35));
    alpha = clamp(alpha * (0.95 + energyAmt() * 0.1), 0.0, 0.98);
    outputEffect(col, alpha, uv);
}
