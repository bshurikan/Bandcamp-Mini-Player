// GT VHS — tape/CRT post-process (Ghostty vhs.glsl · Alex Brinsmead · MIT)

#define GT_CRT_CURVE 0.02
#define GT_BRIGHTNESS 1.8
#define GT_DISTORTION 1.0
#define GT_TAPE_WEAR 1.75
#define GT_COLOR_BLEED 2.0
#define GT_VIGNETTE 0.35
#define GT_STATIC 0.9

float gt_hash(vec2 p) {
    p = fract(p * vec2(443.8975, 397.2973));
    p += dot(p, p + 19.19);
    return fract(p.x * p.y);
}

void main() {
    vec2 uv = screenUv();
    vec2 cc = uv - 0.5;
    vec2 wuv = clamp(uv + cc * (dot(cc, cc) * GT_CRT_CURVE), 0.0, 1.0);
    wuv.x += (sin(wuv.y * 40.0 + iTime * 0.5) * 0.000375
        + sin(wuv.y * 80.0 + iTime * 0.2) * 0.0001875
        + (gt_hash(vec2(floor(wuv.y * iResolution.y), floor(iTime * 20.0))) - 0.5) * 0.0006) * GT_DISTORTION;
    float tracking_y = fract(iTime * 0.04);
    float band = smoothstep(0.05, 0.0, min(abs(wuv.y - tracking_y), 1.0 - abs(wuv.y - tracking_y)));
    float h_offset = band * (gt_hash(vec2(floor(wuv.y * iResolution.y * 0.5), iTime * 3.0)) - 0.5) * 0.006 * GT_DISTORTION;
    float burst_cycle = floor(iTime / 30.0);
    float burst_start = gt_hash(vec2(burst_cycle, 88.0)) * 25.0;
    float burst_time = mod(iTime, 30.0);
    bool burst_active = burst_time > burst_start && burst_time < burst_start + 5.0;
    float jump_seed = floor(iTime * 2.0);
    float jump_offset = burst_active ? (gt_hash(vec2(jump_seed, 11.3)) - 0.5) * 0.08 * GT_DISTORTION : 0.0;
    vec2 sample_uv = fract(wuv + vec2(h_offset, jump_offset));
    float aberr = (0.0003 + band * 0.0015) * GT_COLOR_BLEED;
    vec3 color;
    color.r = texture(iChannel0, sample_uv + vec2(aberr, 0.0)).r;
    color.g = texture(iChannel0, sample_uv).g;
    color.b = texture(iChannel0, sample_uv - vec2(aberr, 0.0)).b;
    float px = 1.0 / iResolution.x;
    vec3 s_r1 = texture(iChannel0, sample_uv + vec2(px, 0.0)).rgb;
    vec3 s_r2 = texture(iChannel0, sample_uv + vec2(px * 3.0, 0.0)).rgb;
    vec3 nb = s_r1 * 0.4 + s_r2 * 0.6;
    float luma = dot(color, vec3(0.299, 0.587, 0.114));
    color = luma + mix(color - luma, nb - dot(nb, vec3(0.299, 0.587, 0.114)), 0.5 * GT_COLOR_BLEED);
    if (burst_active) {
        float bm = smoothstep(0.7, 0.95, wuv.y);
        if (bm > 0.0) {
            float t = fract(iTime * 43.0);
            vec2 sc = vec2(floor(wuv.x * iResolution.x / 10.0), wuv.y * iResolution.y);
            color = mix(color, vec3(1.0), step(0.93, fract(sin(dot(sc, vec2(12.9898 + t, 78.233 + t))) * 43758.5453)) * bm * 0.4 * GT_DISTORTION);
        }
    }
    if (jump_offset == 0.0 && wuv.y > 0.97) {
        float hs = smoothstep(0.98, 1.0, wuv.y);
        color += hs * (gt_hash(vec2(wuv.x * iResolution.x, floor(iTime * 15.0))) * 2.0 - 1.0) * 0.15 * GT_TAPE_WEAR;
    }
    color *= GT_BRIGHTNESS;
    float tg = fract(iTime);
    float cn1 = gt_hash(uv * iResolution.xy + tg * 100.0) - 0.5;
    float cn2 = gt_hash(uv * iResolution.xy + tg * 200.0) - 0.5;
    float gl = dot(color, vec3(0.299, 0.587, 0.114));
    color += (color - gl) * vec3(cn1, cn2, -cn1) * 0.15 * GT_TAPE_WEAR;
    color += cn1 * 0.05 * GT_TAPE_WEAR;
    color *= mix(vec3(1.0), vec3(1.03, 1.01, 0.96), GT_TAPE_WEAR);
    vec2 vig = uv * (1.0 - uv);
    color *= mix(1.0, clamp(vig.x * vig.y * 15.0, 0.0, 1.0), GT_VIGNETTE);
    float st = fract(iTime * 20.0);
    color = mix(color, vec3(1.0), step(1.0 - 0.001 * GT_STATIC, gt_hash(vec2(floor(uv.x * iResolution.x / 10.0), floor(uv.y * iResolution.y / 2.0) + st * 500.0) + st * 77.0)) * 0.15 * GT_STATIC);
    outputPostProcess(color, uv);
}
