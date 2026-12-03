// Star Nest — Pablo Román Andrioli
// https://www.shadertoy.com/view/MdX3Rr (featured by iq/2013)
// MIT License

#define SN_ITERATIONS 15
#define SN_FORMUPARAM 0.530
#define SN_VOLSTEPS 14
#define SN_STEPSIZE 0.100
#define SN_ZOOM 0.800
#define SN_TILE 0.850
#define SN_SPEED 0.004
#define SN_BRIGHTNESS 0.0015
#define SN_DARKMATTER 0.300
#define SN_DISTFADING 0.760
#define SN_SATURATION 0.800

void main() {
    vec2 fc = shadertoyFragCoord();
    vec2 uv = fc / iResolution.xy - 0.5;
    uv.y *= iResolution.y / iResolution.x;
    vec3 dir = vec3(uv * SN_ZOOM, 1.0);
    float t = iTime * SN_SPEED * playAmt() + 0.25;

    float a1 = 0.5 + sin(t * 0.31) * 1.2;
    float a2 = 0.8 + cos(t * 0.23) * 1.1;
    mat2 rot1 = mat2(cos(a1), sin(a1), -sin(a1), cos(a1));
    mat2 rot2 = mat2(cos(a2), sin(a2), -sin(a2), cos(a2));
    dir.xz *= rot1;
    dir.xy *= rot2;
    vec3 from = vec3(1.0, 0.5, 0.5);
    from += vec3(t * 2.0, t, -2.0);
    from.xz *= rot1;
    from.xy *= rot2;

    float s = 0.1;
    float fade = 1.0;
    vec3 v = vec3(0.0);
    for (int r = 0; r < SN_VOLSTEPS; r++) {
        vec3 p = from + s * dir * 0.5;
        p = abs(vec3(SN_TILE) - mod(p, vec3(SN_TILE * 2.0)));
        float pa = 0.0;
        float a = pa;
        for (int i = 0; i < SN_ITERATIONS; i++) {
            p = abs(p) / dot(p, p) - SN_FORMUPARAM;
            a += abs(length(p) - pa);
            pa = length(p);
        }
        float dm = max(0.0, SN_DARKMATTER - a * a * 0.001);
        a *= a * a;
        if (r > 3) fade *= 1.0 - dm;
        v += fade;
        v += vec3(s, s * s, s * s * s * s) * a * SN_BRIGHTNESS * fade;
        fade *= SN_DISTFADING;
        s += SN_STEPSIZE;
    }
    v = mix(vec3(length(v)), v, SN_SATURATION);
    vec3 paint = v * 0.01;
    paint = pow(clamp(paint, 0.0, 1.0), vec3(0.9));
    paint *= 1.2 + 0.08 * energyAmt();
    paint = clamp(paint, 0.0, 1.0);
    float mixAmt = 0.55 + 0.08 * energyAmt();
    outputLayer(paint, clamp(mixAmt, 0.0, 1.0));
}
