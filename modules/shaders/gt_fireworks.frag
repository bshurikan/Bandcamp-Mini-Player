// GT Fireworks — full-screen overlay (BigWings · CC BY-NC-SA 3.0).

#define GT_NUM_EXPLOSIONS 3.0
#define GT_NUM_PARTICLES 42.0
#define GT_MOD3 vec3(0.1031, 0.11369, 0.13787)
#define GT_S(x, y, z) smoothstep(x, y, z)
#define GT_B(x, y, z, w) GT_S(x - z, x + z, w) * GT_S(y + z, y - z, w)

vec3 gt_hash31(float p) {
    vec3 p3 = fract(vec3(p) * GT_MOD3);
    p3 += dot(p3, p3.yzx + 19.19);
    return fract(vec3((p3.x + p3.y) * p3.z, (p3.x + p3.z) * p3.y, (p3.y + p3.z) * p3.x));
}

float gt_light(vec2 uv, vec2 pos, float size) {
    uv -= pos;
    size *= size;
    return size / dot(uv, uv);
}

vec3 gt_explosion(vec2 uv, vec2 p, float seed, float t) {
    vec3 col = vec3(0.0);
    vec3 en = gt_hash31(seed);
    vec3 baseCol = en;
    for (float i = 0.0; i < GT_NUM_PARTICLES; i++) {
        vec3 n = gt_hash31(i) - 0.5;
        vec2 startP = p - vec2(0.0, t * t * 0.1);
        vec2 endP = startP + normalize(n.xy) * n.z - vec2(0.0, t * 0.2);
        float pt = 1.0 - pow(t - 1.0, 2.0);
        vec2 pos = mix(p, endP, pt);
        float size = mix(0.01, 0.005, GT_S(0.0, 0.1, pt));
        size *= GT_S(1.0, 0.1, pt);
        float sparkle = sin((pt + n.z) * 21.0) * 0.5 + 0.5;
        sparkle = pow(sparkle, pow(en.x, 3.0) * 50.0) * mix(0.01, 0.01, en.y * n.y);
        size += sparkle * GT_B(en.x, en.y, en.z, t);
        col += baseCol * gt_light(uv, pos, size);
    }
    return col;
}

vec3 gt_rainbow(vec3 c) {
    float avg = (c.r + c.g + c.b) / 3.0;
    c = avg + (c - avg) * sin(vec3(0.0, 0.333, 0.666) + iTime);
    c += sin(vec3(0.4, 0.3, 0.3) * iTime + vec3(1.1244, 3.43215, 6.435)) * vec3(0.4, 0.1, 0.5);
    return c;
}

void main() {
    vec2 uv = screenUv();
    vec2 p = uv;
    p.x -= 0.5;
    p.x *= iResolution.x / iResolution.y;
    p.y = -p.y + 1.0;

    float t = iTime * 0.5 * playAmt();
    vec3 c = vec3(0.0);
    for (float i = 0.0; i < GT_NUM_EXPLOSIONS; i++) {
        float et = t + i * 1234.45235;
        float id = floor(et);
        et -= id;
        vec2 ep = gt_hash31(id).xy;
        ep.x -= 0.5;
        ep.x *= 1.6;
        c += gt_explosion(p, ep, id, et);
    }
    c = gt_rainbow(c);

    float alpha = clamp(length(c) * 0.35, 0.0, 0.85);
    outputEffect(c, alpha, uv);
}
