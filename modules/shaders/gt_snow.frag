// GT Snow — additive overlay (cover stays native; Plus blend in Qt paint).

#define GT_LAYERS 28
#define GT_DEPTH 0.5
#define GT_WIDTH 0.3
#define GT_SPEED 0.6

void main() {
    vec2 uv = screenUv();
    const mat3 p = mat3(
        13.323122, 23.5112, 21.71123,
        21.1212, 28.7312, 11.9312,
        21.8112, 14.7212, 61.3934
    );
    float t = iTime * playAmt();
    vec3 acc = vec3(0.0);
    float dof = 5.0 * sin(t * 0.1);
    for (int i = 0; i < GT_LAYERS; i++) {
        float fi = float(i);
        vec2 q = -uv * (1.0 + fi * GT_DEPTH);
        q += vec2(
            q.y * (GT_WIDTH * mod(fi * 7.238917, 1.0) - GT_WIDTH * 0.5),
            GT_SPEED * t / (1.0 + fi * GT_DEPTH * 0.03)
        );
        vec3 n = vec3(floor(q), 31.189 + fi);
        vec3 m = floor(n) * 0.00001 + fract(n);
        vec3 mp = (31415.9 + m) / fract(p * m);
        vec3 r = fract(mp);
        vec2 s = abs(mod(q, 1.0) - 0.5 + 0.9 * r.xy - 0.45);
        s += 0.01 * abs(2.0 * fract(10.0 * q.yx) - 1.0);
        float d = 0.6 * max(s.x - s.y, s.x + s.y) + max(s.x, s.y) - 0.01;
        float edge = 0.005 + 0.05 * min(0.5 * abs(fi - 5.0 - dof), 1.0);
        acc += vec3(smoothstep(edge, -edge, d) * (r.x / (1.0 + 0.02 * fi * GT_DEPTH)));
    }
    vec3 col = vec3(1.0) * clamp(length(acc) * 2.2, 0.0, 1.0);
    float alpha = clamp(length(acc) * (0.85 + energyAmt() * 0.15), 0.0, 1.0);
    outputEffect(col, alpha, uv);
}
