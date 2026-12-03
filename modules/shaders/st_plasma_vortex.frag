// Plasma Vortex — https://www.shadertoy.com/view/DldfWj
// Modified from https://www.shadertoy.com/view/WtfXRj

float pv_rand(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453123);
}

float pv_noise(vec2 p) {
    vec2 i = floor(p);
    vec2 f = fract(p);
    vec2 u = f * f * (3.0 - 2.0 * f);
    float a = pv_rand(i + vec2(0.0, 0.0));
    float b = pv_rand(i + vec2(1.0, 0.0));
    float c = pv_rand(i + vec2(0.0, 1.0));
    float d = pv_rand(i + vec2(1.0, 1.0));
    return (a + (b - a) * u.x + (c - a) * u.y + (a - b - c + d) * u.x * u.y) * 0.25;
}

float pv_mirror(float t, float r) {
    t = fract(t + r);
    return 2.0 * abs(t - 0.5);
}

float pv_radial_noise(float t, float d, float time) {
    const float SCALE = 45.0;
    d = pow(d, 0.01);
    float doff = -time * 0.07;
    vec2 p = vec2(pv_mirror(t, 0.1), d + doff);
    float f1 = pv_noise(p * SCALE);
    p = 2.1 * vec2(pv_mirror(t, 0.4), d + doff);
    float f2 = pv_noise(p * SCALE);
    p = 3.7 * vec2(pv_mirror(t, 0.8), d + doff);
    float f3 = pv_noise(p * SCALE);
    p = 5.8 * vec2(pv_mirror(t, 0.0), d + doff);
    float f4 = pv_noise(p * SCALE);
    return pow((f1 + 0.5 * f2 + 0.25 * f3 + 0.125 * f4) * 3.0, 1.0);
}

vec3 pv_colorize(float x) {
    x = clamp(x, 0.0, 1.0);
    vec3 c = mix(vec3(0.0, 0.0, 1.1), vec3(0.0, 1.0, 1.0), x);
    c = mix(c, vec3(1.0, 1.0, 1.0), x * 4.0 - 3.0) * x;
    c = max(c, vec3(0.0));
    c = mix(c, vec3(1.0, 0.25, 1.0), smoothstep(1.0, 0.2, x) * smoothstep(0.15, 0.9, x));
    return c;
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    float time = iTime * playAmt();
    vec2 uv = (fragCoord * 2.0 - iResolution.xy) / iResolution.y * 0.5;
    float d = dot(uv, uv);
    float t = atan(uv.y, uv.x) / 6.28318530718;
    float v = pv_radial_noise(t, d, time);
    v = v * 2.5 - 1.4;
    v = mix(0.0, v, 0.8 * smoothstep(0.0, 0.8, d));
    vec3 paint = pv_colorize(v);
    paint *= 1.08 + 0.10 * energyAmt();
    paint = clamp(paint, 0.0, 1.0);
    // Additive glow: keep dark regions fully transparent so cover art is not dimmed.
    float lum = max(paint.r, max(paint.g, paint.b));
    float a = smoothstep(0.06, 0.48, lum);
    a *= 0.92 + 0.08 * energyAmt();
    outputLayer(paint, a);
}
