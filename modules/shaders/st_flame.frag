// Flame — anatole duprat (XT95) · shadertoy.com/view/MdX3zr · 2013
// License Creative Commons Attribution-NonCommercial-ShareAlike 3.0 Unported.
// Additive overlay port for IV (black empty → glow over cover).

// 3D noise (Las^Mercury) — distinct from header noise(vec2).
float st_flame_noise3(vec3 p) {
    vec3 i = floor(p);
    vec4 a = dot(i, vec3(1.0, 57.0, 21.0)) + vec4(0.0, 57.0, 21.0, 78.0);
    vec3 f = cos((p - i) * acos(-1.0)) * (-0.5) + 0.5;
    a = mix(sin(cos(a) * a), sin(cos(1.0 + a) * (1.0 + a)), f.x);
    a.xy = mix(a.xz, a.yw, f.y);
    return mix(a.x, a.y, f.z);
}

float st_flame_sphere(vec3 p, vec4 spr) {
    return length(spr.xyz - p) - spr.w;
}

float st_flame_sdf(vec3 p, float t) {
    float d = st_flame_sphere(p * vec3(1.0, 0.5, 1.0), vec4(0.0, -1.0, 0.0, 1.0));
    return d
        + (st_flame_noise3(p + vec3(0.0, t * 2.0, 0.0)) + st_flame_noise3(p * 3.0) * 0.5)
            * 0.25
            * p.y;
}

float st_flame_scene(vec3 p, float t) {
    return min(100.0 - length(p), abs(st_flame_sdf(p, t)));
}

vec4 st_flame_raymarch(vec3 org, vec3 dir, float t) {
    float d = 0.0;
    float glow = 0.0;
    float eps = 0.02;
    vec3 p = org;
    bool glowed = false;
    for (int i = 0; i < 64; i++) {
        d = st_flame_scene(p, t) + eps;
        p += d * dir;
        if (d > eps) {
            if (st_flame_sdf(p, t) < 0.0) {
                glowed = true;
            }
            if (glowed) {
                glow = float(i) / 64.0;
            }
        }
    }
    return vec4(p, glow);
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 v = -1.0 + 2.0 * fragCoord.xy / iResolution.xy;
    v.x *= iResolution.x / iResolution.y;

    float t = iTime * playAmt();
    vec3 org = vec3(0.0, -2.0, 4.0);
    vec3 dir = normalize(vec3(v.x * 1.6, -v.y, -1.5));

    vec4 p = st_flame_raymarch(org, dir, t);
    float glow = p.w;
    vec4 col = mix(vec4(1.0, 0.5, 0.1, 1.0), vec4(0.1, 0.5, 1.0, 1.0), p.y * 0.02 + 0.4);
    float a = clamp(pow(glow * 2.0, 4.0), 0.0, 1.0);
    a *= 0.85 + energyAmt() * 0.15;
    outputEffect(col.rgb, a, screenUv());
}
