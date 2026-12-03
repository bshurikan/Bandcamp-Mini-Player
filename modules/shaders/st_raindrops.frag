// Raindrops on glass — Zavie · shadertoy.com/view/ldfyzl · CC BY 3.0
// Overlay: refracts iChannel0 in ripple zones; native cover stays sharp underneath.

#define ST_MAX_RADIUS 2.0
#define ST_HASHSCALE1 0.1031
#define ST_HASHSCALE3 vec3(0.1031, 0.1030, 0.0973)

float st_hash12(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * ST_HASHSCALE1);
    p3 += dot(p3, p3.yzx + 19.19);
    return fract((p3.x + p3.y) * p3.z);
}

vec2 st_hash22(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * ST_HASHSCALE3);
    p3 += dot(p3, p3.yzx + 19.19);
    return fract((p3.xx + p3.yz) * p3.zy);
}

void main() {
    vec2 uv = screenUv();
    float t = iTime * playAmt();
    float res = 10.0 * exp2(-3.0 / max(iResolution.x, 1.0));
    vec2 fc = screenPx();
    vec2 ruv = fc / iResolution.y * res;
    vec2 p0 = floor(ruv);

    vec2 circles = vec2(0.0);
    for (float j = -ST_MAX_RADIUS; j <= ST_MAX_RADIUS; j++) {
        for (float i = -ST_MAX_RADIUS; i <= ST_MAX_RADIUS; i++) {
            vec2 pi = p0 + vec2(i, j);
            vec2 hsh = st_hash22(pi);
            vec2 p = pi + st_hash22(hsh);
            float rt = fract(0.3 * t + st_hash12(hsh));
            vec2 v = p - ruv;
            float d = length(v) - (ST_MAX_RADIUS + 1.0) * rt;
            float h = 1e-3;
            float d1 = d - h;
            float d2 = d + h;
            float p1 = sin(31.0 * d1) * smoothstep(-0.6, -0.3, d1) * smoothstep(0.0, -0.3, d1);
            float p2 = sin(31.0 * d2) * smoothstep(-0.6, -0.3, d2) * smoothstep(0.0, -0.3, d2);
            circles += 0.5 * normalize(v) * ((p2 - p1) / (2.0 * h) * (1.0 - rt) * (1.0 - rt));
        }
    }
    circles /= (ST_MAX_RADIUS * 2.0 + 1.0) * (ST_MAX_RADIUS * 2.0 + 1.0);

    float intensity = mix(0.01, 0.15, smoothstep(0.1, 0.6, abs(fract(0.05 * t + 0.5) * 2.0 - 1.0)));
    vec3 n = vec3(circles, sqrt(max(0.0, 1.0 - dot(circles, circles))));
    vec2 samp = clamp(uv - intensity * n.xy * (2.0 / iResolution.y), 0.0, 1.0);
    vec3 refr = texture(iChannel0, samp).rgb;
    vec3 spec = vec3(5.0 * pow(clamp(dot(n, normalize(vec3(1.0, 0.7, 0.5))), 0.0, 1.0), 6.0));
    float ripple = length(n.xy);
    float alpha = clamp(smoothstep(0.002, 0.055, ripple) * mix(0.55, 0.98, intensity), 0.0, 0.98);
    vec3 col = refr + spec;
    outputEffect(col, alpha, uv);
}
