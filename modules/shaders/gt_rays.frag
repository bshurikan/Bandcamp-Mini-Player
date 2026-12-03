// GT Rays — god-rays from above, over cover art (adapted from Ghostty underwater · lljGDt)

float gt_rayStrength(vec2 raySource, vec2 rayDir, vec2 coord, float seedA, float seedB, float speed) {
    vec2 toPix = coord - raySource;
    float dist = length(toPix);
    vec2 dir = toPix / max(dist, 1e-4);
    float cosAngle = dot(dir, rayDir);
    float dither = hash21(coord * 0.007) * 0.025 - 0.012;
    float ray = clamp(
        (0.52 + 0.18 * sin(cosAngle * seedA + iTime * speed * playAmt())) +
        (0.38 + 0.22 * cos(-cosAngle * seedB + iTime * speed * playAmt() * 0.9)) + dither,
        0.0, 1.0);
    ray *= exp(-dist * 0.0014);
    return ray;
}

void main() {
    vec2 uv = screenUv();
    vec2 coord = screenPx();
    float h = iResolution.y;
    float w = iResolution.x;
    vec2 rayPos1 = vec2(w * 0.32, -0.1 * h);
    vec2 rayDir1 = normalize(vec2(0.22, 1.0));
    vec2 rayPos2 = vec2(w * 0.72, -0.15 * h);
    vec2 rayDir2 = normalize(vec2(-0.18, 1.0));
    float r1 = gt_rayStrength(rayPos1, rayDir1, coord, 36.2214, 21.11349, 1.1);
    float r2 = gt_rayStrength(rayPos2, rayDir2, coord, 22.39910, 18.0234, 0.85);
    float rays = r1 * 0.55 + r2 * 0.5;
    vec3 col = vec3(0.82, 0.92, 1.0) * rays;
    col *= 0.55 + 0.45 * smoothstep(0.0, 0.85, uv.y);
    float alpha = clamp(rays * (0.58 + energyAmt() * 0.18), 0.0, 0.78);
    outputEffect(col, alpha, uv);
}
