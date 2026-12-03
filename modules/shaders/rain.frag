// Heartfelt (rain on glass — drop layer only, no background texture)
// Martijn Steinrucken aka BigWings — https://www.shadertoy.com/view/ltffzl
// License: CC BY-NC-SA 3.0

#define HF_S(a, b, t) smoothstep(a, b, t)

float hf_N13(float p) {
    vec3 p3 = fract(vec3(p) * vec3(0.1031, 0.11369, 0.13787));
    p3 += dot(p3, p3.yzx + 19.19);
    return fract((p3.x + p3.y) * p3.z);
}

vec3 hf_N13v(float p) {
    vec3 p3 = fract(vec3(p) * vec3(0.1031, 0.11369, 0.13787));
    p3 += dot(p3, p3.yzx + 19.19);
    return fract(vec3((p3.x + p3.y) * p3.z, (p3.x + p3.z) * p3.y, (p3.y + p3.z) * p3.x));
}

float hf_N(float t) {
    return fract(sin(t * 12345.564) * 7658.76);
}

float hf_Saw(float b, float t) {
    return HF_S(0.0, b, t) * HF_S(1.0, b, t);
}

vec2 hf_DropLayer2(vec2 uv, float t) {
    vec2 UV = uv;
    uv.y += t * 0.75;
    vec2 a = vec2(6.0, 1.0);
    vec2 grid = a * 2.0;
    vec2 id = floor(uv * grid);
    float colShift = hf_N(id.x);
    uv.y += colShift;
    id = floor(uv * grid);
    vec3 n = hf_N13v(id.x * 35.2 + id.y * 2376.1);
    vec2 st = fract(uv * grid) - vec2(0.5, 0.0);
    float x = n.x - 0.5;
    float y = UV.y * 20.0;
    float wiggle = sin(y + sin(y));
    x += wiggle * (0.5 - abs(x)) * (n.z - 0.5);
    x *= 0.7;
    float ti = fract(t + n.z);
    y = (hf_Saw(0.85, ti) - 0.5) * 0.9 + 0.5;
    vec2 p = vec2(x, y);
    float d = length((st - p) * a.yx);
    float mainDrop = HF_S(0.4, 0.0, d);
    float r = sqrt(HF_S(1.0, y, st.y));
    float cd = abs(st.x - x);
    float trail = HF_S(0.23 * r, 0.15 * r * r, cd);
    float trailFront = HF_S(-0.02, 0.02, st.y - y);
    trail *= trailFront * r * r;
    y = UV.y;
    float trail2 = HF_S(0.2 * r, 0.0, cd);
    float droplets = max(0.0, (sin(y * (1.0 - y) * 120.0) - st.y)) * trail2 * trailFront * n.z;
    y = fract(y * 10.0) + (st.y - 0.5);
    float dd = length(st - vec2(x, y));
    droplets = HF_S(0.3, 0.0, dd);
    float m = mainDrop + droplets * r * trailFront;
    return vec2(m, trail);
}

float hf_StaticDrops(vec2 uv, float t) {
    uv *= 40.0;
    vec2 id = floor(uv);
    uv = fract(uv) - 0.5;
    vec3 n = hf_N13v(id.x * 107.45 + id.y * 3543.654);
    vec2 p = (n.xy - 0.5) * 0.7;
    float d = length(uv - p);
    float fade = hf_Saw(0.025, fract(t + n.z));
    return HF_S(0.3, 0.0, d) * fract(n.z * 10.0) * fade;
}

vec2 hf_Drops(vec2 uv, float t, float l0, float l1, float l2) {
    float s = hf_StaticDrops(uv, t) * l0;
    vec2 m1 = hf_DropLayer2(uv, t) * l1;
    vec2 m2 = hf_DropLayer2(uv * 1.85, t) * l2;
    float c = s + m1.x + m2.x;
    c = HF_S(0.3, 1.0, c);
    return vec2(c, max(m1.y * l0, m2.y * l1));
}

void main() {
    vec2 fc = shadertoyFragCoord();
    vec2 uv = (fc - 0.5 * iResolution.xy) / iResolution.y;
    float T = iTime * playAmt();
    float t = T * 0.2;
    float rainAmount = sin(T * 0.05) * 0.3 + 0.72;
    rainAmount *= 0.85 + energyAmt() * 0.15;
    float zoom = -cos(T * 0.2);
    uv *= 0.7 + zoom * 0.3;
    float staticDrops = HF_S(-0.5, 1.0, rainAmount) * 2.0;
    float layer1 = HF_S(0.25, 0.75, rainAmount);
    float layer2 = HF_S(0.0, 0.5, rainAmount);
    vec2 c = hf_Drops(uv, t, staticDrops, layer1, layer2);
    float fog = 0.04 + 0.03 * sin(T * 0.08);
    float alpha = clamp(c.x * (0.82 + energyAmt() * 0.2) + c.y * 0.15 + fog, 0.0, 0.82);
    vec3 col = mix(vec3(0.75, 0.85, 0.95), vec3(0.92, 0.96, 1.0), c.x);
    outputEffect(col, alpha, screenUv());
}
