// GT Sparks — rising embers overlay (Ghostty sparks-from-fire · CC BY 3.0 · jaszunio15)
// Original voronoi spark algorithm; boosted for IV overlay visibility.

#define GT_SMOKE_INTENSITY 0.48
#define GT_PARTICLES_ALPHA 0.9
#define GT_SMOKE_ALPHA 0.28
#define GT_LAYERS 8
#define GT_PARTICLE_SIZE 0.0046
#define GT_PARTICLE_SCALE vec2(0.5, 1.6)
#define GT_PARTICLE_SCALE_VAR vec2(0.25, 0.2)
#define GT_BLOOM_SCALE vec2(0.5, 0.8)
#define GT_BLOOM_SCALE_VAR vec2(0.3, 0.1)
#define GT_SPARK_COLOR (vec3(1.0, 0.4, 0.05) * 3.2)
#define GT_BLOOM_COLOR (vec3(1.0, 0.4, 0.05) * 2.0)
#define GT_SMOKE_COLOR (vec3(1.0, 0.43, 0.1) * 0.55)
#define GT_SIZE_MOD 1.05
#define GT_MOVE vec2(0.7, 1.0)
#define GT_MOVE_SPEED 0.26
#define GT_ANIM_SPEED 0.72

float gt_hash12(vec2 x) {
    return fract(sin(dot(x, vec2(52.127, 61.2871))) * 521.582);
}

vec2 gt_hash22(vec2 x) {
    return fract(sin(x * mat2(20.52, 24.1994, 70.291, 80.171)) * 492.194);
}

vec2 gt_noise22(vec2 uv) {
    vec2 f = smoothstep(0.0, 1.0, fract(uv));
    vec2 uv00 = floor(uv);
    vec2 uv01 = uv00 + vec2(0.0, 1.0);
    vec2 uv10 = uv00 + vec2(1.0, 0.0);
    vec2 uv11 = uv00 + vec2(1.0, 1.0);
    vec2 v0 = mix(gt_hash22(uv00), gt_hash22(uv01), f.y);
    vec2 v1 = mix(gt_hash22(uv10), gt_hash22(uv11), f.y);
    return mix(v0, v1, f.x);
}

float gt_noise12(vec2 uv) {
    vec2 f = smoothstep(0.0, 1.0, fract(uv));
    vec2 uv00 = floor(uv);
    vec2 uv01 = uv00 + vec2(0.0, 1.0);
    vec2 uv10 = uv00 + vec2(1.0, 0.0);
    vec2 uv11 = uv00 + vec2(1.0, 1.0);
    float v0 = mix(gt_hash12(uv00), gt_hash12(uv01), f.y);
    float v1 = mix(gt_hash12(uv10), gt_hash12(uv11), f.y);
    return mix(v0, v1, f.x);
}

float gt_layeredNoise(vec2 uv, float sizeMod, float alphaMod, int layers, float animation) {
    float n = 0.0;
    float alpha = 1.0;
    float size = 1.0;
    vec2 offset = vec2(0.0);
    for (int i = 0; i < layers; i++) {
        offset += gt_hash22(vec2(alpha, size)) * 10.0;
        n += gt_noise12(uv * size + iTime * animation * 8.0 * GT_MOVE * GT_MOVE_SPEED + offset) * alpha;
        alpha *= alphaMod;
        size *= sizeMod;
    }
    return n * (1.0 - alphaMod) / (1.0 - pow(alphaMod, float(layers)));
}

vec2 gt_rotate(vec2 p, float deg) {
    float s = sin(deg);
    float c = cos(deg);
    return mat2(c, -s, s, c) * p;
}

vec2 gt_voronoiPoint(vec2 root, float deg) {
    vec2 point = gt_hash22(root) - 0.5;
    float s = sin(deg);
    float c = cos(deg);
    point = mat2(c, -s, s, c) * point * 0.66;
    return point + root + 0.5;
}

float gt_degFromRoot(vec2 uv) {
    return iTime * GT_ANIM_SPEED * (gt_hash12(uv) - 0.5) * 2.0;
}

vec2 gt_jitter(vec2 point, vec2 range, vec2 uv) {
    return point + (gt_hash22(uv) - 0.5) * range;
}

vec3 gt_fireParticles(vec2 uv, vec2 originalUV) {
    vec3 particles = vec3(0.0);
    vec2 rootUV = floor(uv);
    float deg = gt_degFromRoot(rootUV);
    vec2 pointUV = gt_voronoiPoint(rootUV, deg);
    vec2 tempUV = uv + (gt_noise22(uv * 2.0) - 0.5) * 0.1;
    tempUV -= (gt_noise22(uv * 3.0 + iTime) - 0.5) * 0.07;
    float dist = length(gt_rotate(tempUV - pointUV, 0.7) * gt_jitter(GT_PARTICLE_SCALE, GT_PARTICLE_SCALE_VAR, rootUV));
    float distBloom = length(gt_rotate(tempUV - pointUV, 0.7) * gt_jitter(GT_BLOOM_SCALE, GT_BLOOM_SCALE_VAR, rootUV));
    particles += (1.0 - smoothstep(GT_PARTICLE_SIZE * 0.5, GT_PARTICLE_SIZE * 3.6, dist)) * GT_SPARK_COLOR;
    particles += pow((1.0 - smoothstep(0.0, GT_PARTICLE_SIZE * 7.5, distBloom)), 2.6) * GT_BLOOM_COLOR;
    float border = (gt_hash12(rootUV) - 0.5) * 2.0;
    float disappear = 1.0 - smoothstep(border, border + 1.1, originalUV.y);
    border = (gt_hash12(rootUV + 0.214) - 1.8) * 0.7;
    float appear = smoothstep(border - 0.35, border + 0.95, originalUV.y);
    return particles * disappear * appear;
}

vec3 gt_layeredSparks(vec2 uv, float smoke) {
    vec3 particles = vec3(0.0);
    float size = 1.0;
    float alpha = 1.0;
    vec2 offset = vec2(0.0);
    for (int i = 0; i < GT_LAYERS; i++) {
        vec2 noiseOffset = (gt_noise22(uv * size * 2.0 + 0.5) - 0.5) * 0.15;
        vec2 bokehUV = uv * size + iTime * GT_MOVE * GT_MOVE_SPEED + offset + noiseOffset;
        particles += gt_fireParticles(bokehUV, uv) * alpha * (1.0 - smoothstep(0.0, 1.0, smoke) * (float(i) / float(GT_LAYERS)));
        offset += gt_hash22(vec2(alpha, alpha)) * 10.0;
        alpha *= GT_PARTICLES_ALPHA;
        size *= GT_SIZE_MOD;
    }
    return particles;
}

void main() {
    vec2 uv = screenUv();
    vec2 sparkUv = gtAspectCoord(uv) * 1.15;
    float edge = max(abs(sparkUv.x) / 1.75, abs(sparkUv.y + 0.08) / 1.55);
    float vignette = 1.0 - smoothstep(0.88, 1.12, edge);
    float smokeIntensity = gt_layeredNoise(sparkUv * 10.0 + iTime * 4.0 * GT_MOVE * GT_MOVE_SPEED, 1.7, 0.7, 6, 0.2);
    smokeIntensity *= pow(1.0 - smoothstep(-1.85, 1.35, sparkUv.y), 1.45);
    vec3 smoke = smokeIntensity * GT_SMOKE_COLOR * mix(vignette, 1.0, 0.68) * GT_SMOKE_INTENSITY * (GT_SMOKE_ALPHA * 1.35);
    smoke *= pow(gt_layeredNoise(sparkUv * 4.0 + iTime * 0.5 * GT_MOVE * GT_MOVE_SPEED, 1.8, 0.5, 3, 0.2), 2.0) * 1.1;
    vec3 particles = gt_layeredSparks(sparkUv, smokeIntensity);
    vec3 hot = particles;
    vec3 col = hot + smoke + GT_SMOKE_COLOR * 0.018;
    col *= mix(vignette, 1.0, 0.35);
    col = min(col * 1.18, vec3(1.35));
    float alpha = clamp(max(length(hot), length(smoke) * 1.25) * (1.05 + energyAmt() * 0.25), 0.0, 0.97);
    outputEffect(col, alpha, uv);
}
