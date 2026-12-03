// Lava Lamp — https://www.shadertoy.com/view/3sySRK
// Smooth-union metaballs with thickness alpha for IV cover overlay.

float ll_opSmoothUnion(float d1, float d2, float k) {
    float h = clamp(0.5 + 0.5 * (d2 - d1) / k, 0.0, 1.0);
    return mix(d2, d1, h) - k * h * (1.0 - h);
}

float ll_sdSphere(vec3 p, float s) {
    return length(p) - s;
}

float ll_map(vec3 p, float t) {
    float d = 2.0;
    for (int i = 0; i < 16; i++) {
        float fi = float(i);
        float time = t * (fract(fi * 412.531 + 0.513) - 0.5) * 2.0;
        d = ll_opSmoothUnion(
            ll_sdSphere(
                p + sin(time + fi * vec3(52.5126, 64.62744, 632.25)) * vec3(2.0, 2.0, 0.8),
                mix(0.5, 1.0, fract(fi * 412.531 + 0.5124))
            ),
            d,
            0.4
        );
    }
    return d;
}

vec3 ll_calcNormal(vec3 p, float t) {
    const float h = 1e-5;
    const vec2 k = vec2(1.0, -1.0);
    return normalize(
        k.xyy * ll_map(p + k.xyy * h, t)
            + k.yyx * ll_map(p + k.yyx * h, t)
            + k.yxy * ll_map(p + k.yxy * h, t)
            + k.xxx * ll_map(p + k.xxx * h, t)
    );
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 uv = fragCoord / iResolution.xy;
    float t = iTime * playAmt();

    vec3 rayOri = vec3((uv - 0.5) * vec2(iResolution.x / iResolution.y, 1.0) * 6.0, 3.0);
    vec3 rayDir = vec3(0.0, 0.0, -1.0);

    float depth = 0.0;
    vec3 p = rayOri;
    for (int i = 0; i < 64; i++) {
        p = rayOri + rayDir * depth;
        float dist = ll_map(p, t);
        depth += dist;
        if (dist < 1e-6) {
            break;
        }
    }

    depth = min(6.0, depth);
    vec3 n = ll_calcNormal(p, t);
    float b = max(0.0, dot(n, vec3(0.577)));
    vec3 col = (0.5 + 0.5 * cos((b + t * 3.0) + uv.xyx * 2.0 + vec3(0.0, 2.0, 4.0))) * (0.85 + b * 0.35);
    col *= exp(-depth * 0.10);
    col *= 1.25;

    // Stronger mid alpha than Shadertoy, still capped so cover art reads through.
    float a = clamp(1.0 - (depth - 0.5) / 2.6, 0.0, 1.0);
    a = pow(a, 0.65);
    a = min(a * 1.1, 0.88);
    a *= 0.9 + 0.1 * energyAmt();
    outputEffect(col, a, screenUv());
}
