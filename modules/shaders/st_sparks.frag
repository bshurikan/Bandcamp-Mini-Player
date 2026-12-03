// Sparks from fire — Jan Mróz (jaszunio15) · shadertoy.com/view/wl2Gzc · CC BY 3.0
// Faithful Shadertoy port for comparison with GT Sparks (Ghostty-tuned variant)

#define ST_PI 3.1415927
#define ST_TWO_PI 6.283185
#define ST_ANIMATION_SPEED 1.0
#define ST_MOVEMENT_SPEED 0.65
#define ST_MOVEMENT_DIRECTION vec2(0.7, -1.0)
#define ST_SPARK_ROT (-0.7)
#define ST_PARTICLE_SIZE 0.009
#define ST_PARTICLE_SCALE vec2(0.5, 1.6)
#define ST_PARTICLE_SCALE_VAR vec2(0.25, 0.2)
#define ST_PARTICLE_BLOOM_SCALE vec2(0.5, 0.8)
#define ST_PARTICLE_BLOOM_SCALE_VAR vec2(0.3, 0.1)
#define ST_SPARK_COLOR (vec3(1.0, 0.4, 0.05) * 1.5)
#define ST_BLOOM_COLOR (vec3(1.0, 0.4, 0.05) * 0.8)
#define ST_SMOKE_COLOR (vec3(1.0, 0.43, 0.1) * 0.8)
#define ST_SIZE_MOD 1.05
#define ST_ALPHA_MOD 0.9
#define ST_LAYERS 15

float st_sp_hash12(vec2 x) {
    return fract(sin(dot(x, vec2(52.127, 61.2871))) * 521.582);
}

vec2 st_sp_hash22(vec2 x) {
    return fract(sin(x * mat2(20.52, 24.1994, 70.291, 80.171)) * 492.194);
}

vec2 st_sp_noise22(vec2 uv) {
    vec2 f = smoothstep(0.0, 1.0, fract(uv));
    vec2 uv00 = floor(uv);
    vec2 uv01 = uv00 + vec2(0.0, 1.0);
    vec2 uv10 = uv00 + vec2(1.0, 0.0);
    vec2 uv11 = uv00 + vec2(1.0, 1.0);
    vec2 v0 = mix(st_sp_hash22(uv00), st_sp_hash22(uv01), f.y);
    vec2 v1 = mix(st_sp_hash22(uv10), st_sp_hash22(uv11), f.y);
    return mix(v0, v1, f.x);
}

float st_sp_noise12(vec2 uv) {
    vec2 f = smoothstep(0.0, 1.0, fract(uv));
    vec2 uv00 = floor(uv);
    vec2 uv01 = uv00 + vec2(0.0, 1.0);
    vec2 uv10 = uv00 + vec2(1.0, 0.0);
    vec2 uv11 = uv00 + vec2(1.0, 1.0);
    float v0 = mix(st_sp_hash12(uv00), st_sp_hash12(uv01), f.y);
    float v1 = mix(st_sp_hash12(uv10), st_sp_hash12(uv11), f.y);
    return mix(v0, v1, f.x);
}

float st_sp_layeredNoise(vec2 uv, float sizeMod, float alphaMod, int layers, float animation) {
    float n = 0.0;
    float alpha = 1.0;
    float size = 1.0;
    vec2 offset = vec2(0.0);
    for (int i = 0; i < layers; i++) {
        offset += st_sp_hash22(vec2(alpha, size)) * 10.0;
        n += st_sp_noise12(uv * size + iTime * playAmt() * animation * 8.0 * ST_MOVEMENT_DIRECTION * ST_MOVEMENT_SPEED + offset) * alpha;
        alpha *= alphaMod;
        size *= sizeMod;
    }
    return n * (1.0 - alphaMod) / (1.0 - pow(alphaMod, float(layers)));
}

vec2 st_sp_rotate(vec2 point, float deg) {
    float s = sin(deg);
    float c = cos(deg);
    return mat2(c, -s, s, c) * point;
}

vec2 st_sp_voronoiPoint(vec2 root, float deg) {
    vec2 point = st_sp_hash22(root) - 0.5;
    float s = sin(deg);
    float c = cos(deg);
    point = mat2(c, -s, s, c) * point * 0.66;
    return point + root + 0.5;
}

float st_sp_degFromRoot(vec2 rootUV) {
    return iTime * playAmt() * ST_ANIMATION_SPEED * (st_sp_hash12(rootUV) - 0.5) * 2.0;
}

vec2 st_sp_randomAround(vec2 point, vec2 range, vec2 rootUV) {
    return point + (st_sp_hash22(rootUV) - 0.5) * range;
}

vec3 st_sp_fireParticles(vec2 uv, vec2 originalUV) {
    vec3 particles = vec3(0.0);
    vec2 rootUV = floor(uv);
    float deg = st_sp_degFromRoot(rootUV);
    vec2 pointUV = st_sp_voronoiPoint(rootUV, deg);
    vec2 tempUV = uv + (st_sp_noise22(uv * 2.0) - 0.5) * 0.1;
    tempUV -= (st_sp_noise22(uv * 3.0 + iTime * playAmt()) - 0.5) * 0.07;
    float dist = length(st_sp_rotate(tempUV - pointUV, ST_SPARK_ROT) * st_sp_randomAround(ST_PARTICLE_SCALE, ST_PARTICLE_SCALE_VAR, rootUV));
    float distBloom = length(st_sp_rotate(tempUV - pointUV, ST_SPARK_ROT) * st_sp_randomAround(ST_PARTICLE_BLOOM_SCALE, ST_PARTICLE_BLOOM_SCALE_VAR, rootUV));
    particles += (1.0 - smoothstep(ST_PARTICLE_SIZE * 0.6, ST_PARTICLE_SIZE * 3.0, dist)) * ST_SPARK_COLOR;
    particles += pow((1.0 - smoothstep(0.0, ST_PARTICLE_SIZE * 6.0, distBloom)), 3.0) * ST_BLOOM_COLOR;
    float border = (st_sp_hash12(rootUV) - 0.5) * 2.0;
    float disappear = 1.0 - smoothstep(border, border + 1.1, originalUV.y);
    border = (st_sp_hash12(rootUV + 0.214) - 1.8) * 0.7;
    float appear = smoothstep(border - 0.35, border + 0.95, originalUV.y);
    return particles * disappear * appear;
}

vec3 st_sp_layeredParticles(vec2 uv, float smoke) {
    vec3 particles = vec3(0.0);
    float size = 1.0;
    float alpha = 1.0;
    vec2 offset = vec2(0.0);
    for (int i = 0; i < ST_LAYERS; i++) {
        vec2 noiseOffset = (st_sp_noise22(uv * size * 2.0 + 0.5) - 0.5) * 0.15;
        vec2 bokehUV = uv * size + iTime * playAmt() * ST_MOVEMENT_DIRECTION * ST_MOVEMENT_SPEED + offset + noiseOffset;
        particles += st_sp_fireParticles(bokehUV, uv) * alpha * (1.0 - smoothstep(0.0, 1.0, smoke) * (float(i) / float(ST_LAYERS)));
        offset += st_sp_hash22(vec2(alpha, alpha)) * 10.0;
        alpha *= ST_ALPHA_MOD;
        size *= ST_SIZE_MOD;
    }
    return particles;
}

void main() {
    vec2 uv = screenUv();
    // Original * 1.8 + circular vignette reads as a center blob on square IV canvases.
    vec2 sparkUv = gtAspectCoord(uv) * 1.05;
    float edge = max(abs(sparkUv.x) / 1.75, abs(sparkUv.y + 0.08) / 1.55);
    float vignette = 1.0 - smoothstep(0.88, 1.12, edge);

    float smokeIntensity = st_sp_layeredNoise(sparkUv * 10.0 + iTime * playAmt() * 4.0 * ST_MOVEMENT_DIRECTION * ST_MOVEMENT_SPEED, 1.7, 0.7, 6, 0.2);
    smokeIntensity *= pow(1.0 - smoothstep(-1.85, 1.35, sparkUv.y), 1.55);
    vec3 smoke = smokeIntensity * ST_SMOKE_COLOR * 1.15 * mix(vignette, 1.0, 0.72);
    smoke *= pow(st_sp_layeredNoise(sparkUv * 4.0 + iTime * playAmt() * 0.5 * ST_MOVEMENT_DIRECTION * ST_MOVEMENT_SPEED, 1.8, 0.5, 3, 0.2), 2.0) * 1.5;
    vec3 particles = st_sp_layeredParticles(sparkUv, smokeIntensity);
    vec3 hot = particles;
    vec3 col = hot + smoke + ST_SMOKE_COLOR * 0.04;
    col *= mix(vignette, 1.0, 0.35);
    col = smoothstep(-0.08, 1.0, col);
    float alpha = clamp(max(length(hot), length(smoke) * 1.3) * (0.9 + energyAmt() * 0.2), 0.0, 0.97);
    outputEffect(col, alpha, uv);
}
