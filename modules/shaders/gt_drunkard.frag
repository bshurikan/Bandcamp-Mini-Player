// GT Drunkard — warped chromatic post-process (Ghostty drunkard.glsl · moni-dz · CC BY-NC-SA 4.0)

#define GT_OCTAVES 10
#define GT_GAIN 0.5
#define GT_LACUNARITY 2.0
#define GT_NOISE_SCALE 1.0
#define GT_NOISE_INTENSITY 0.05
#define GT_ABERRATION_DELTA 0.1
#define GT_SPEED 0.4

vec2 gt_hash2(vec2 p) {
    uvec2 q = uvec2(floatBitsToUint(p.x), floatBitsToUint(p.y));
    q = (q * uvec2(1597334673u, 3812015801u)) ^ (q.yx * uvec2(2798796415u, 1979697793u));
    return vec2(q) * (1.0 / float(0xffffffffu)) * 2.0 - 1.0;
}

float gt_perlin2d(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    return mix(
        mix(dot(gt_hash2(i + vec2(0.0, 0.0)), f - vec2(0.0, 0.0)),
            dot(gt_hash2(i + vec2(1.0, 0.0)), f - vec2(1.0, 0.0)), u.x),
        mix(dot(gt_hash2(i + vec2(0.0, 1.0)), f - vec2(0.0, 1.0)),
            dot(gt_hash2(i + vec2(1.0, 1.0)), f - vec2(1.0, 1.0)), u.x),
        u.y);
}

float gt_fbm(vec2 p) {
    float sum = 0.0;
    float amp = 0.5;
    float freq = 1.0;
    for (int i = 0; i < GT_OCTAVES; i++) {
        sum += amp * gt_perlin2d(p * freq);
        freq *= GT_LACUNARITY;
        amp *= GT_GAIN;
    }
    return sum;
}

void main() {
    vec2 uv = screenUv();
    float time = iTime * GT_SPEED * playAmt();
    vec2 noisePos = uv * GT_NOISE_SCALE + vec2(time);
    float noise = gt_fbm(noisePos) * GT_NOISE_INTENSITY;
    vec3 col;
    col.r = texture(iChannel0, clamp(uv + vec2(noise * (1.0 + GT_ABERRATION_DELTA)), 0.0, 1.0)).r;
    col.g = texture(iChannel0, clamp(uv + vec2(noise), 0.0, 1.0)).g;
    col.b = texture(iChannel0, clamp(uv + vec2(noise * (1.0 - GT_ABERRATION_DELTA)), 0.0, 1.0)).b;
    outputPostProcess(col, uv);
}
