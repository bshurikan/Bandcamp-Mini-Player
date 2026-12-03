// Tidal Wave — https://www.shadertoy.com/view/sc33z4
// Spherical fractal tunnel / wave (grayscale + vignette).

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 u = (fragCoord - 0.6 * iResolution.xy) / iResolution.y;
    u.y = -u.y;

    float t = iTime * playAmt();
    float a = t * 0.15;
    float e = 1.0;
    float R = 0.0;
    float s = 8.0;

    vec3 ro = vec3(sin(a) * 4.3, 0.0, cos(a) * 3.4);
    vec3 f = normalize(-ro);
    vec3 r = normalize(cross(f, vec3(0.6, 1.0, 0.0)));
    vec3 d = mat3(r, cross(r, f), f) * normalize(vec3(u, 1.35));
    vec3 q = ro;
    vec3 H = vec3(0.1);

    for (float i = 0.0; i < 90.0; i++) {
        float l = min(e * s, 0.6 - e) * 0.075;
        s = 8.0;
        q += d * e * R * 0.25;
        R = length(q);
        vec3 p = vec3(
            log(R + 1e-4) * 1.6 - t * 0.35,
            acos(clamp(q.y / R, -1.0, 1.0)) * 2.0 - 1.0,
            atan(q.x, q.z)
        );
        e = p.y - 1.0 + 0.64 * sin(p.z * 3.0 + t * 0.5);
        for (float j = 0.0; j < 7.0; j++) {
            if (s > 1e3) {
                break;
            }
            e += mix(
                -abs(dot(cos(p.zxy * s), 1.0 - sin(p * s))) / s * 0.15,
                -abs(dot(sin(p.yzx * s), 0.5 - cos(p * s))) / s,
                0.5
            );
            s *= 2.0;
        }
        vec3 h = 0.5 + 0.5 * cos(6.28318 * (vec3(0.52, 0.32, 0.68) + p.z * 0.15 + p.x * 0.05));
        H += l * h;
    }

    vec3 c = clamp((H * (1.95 * H + 0.03)) / (H * (2.11 * H + 0.43) + 0.19), 0.0, 1.0);
    float lum = dot(c, vec3(0.2126, 0.7152, 0.0722));
    float vig = 1.0 - 0.35 * dot(u, u);
    // Greyscale; outputEffect applies themeTint when Use Theme Colors is on.
    vec3 col = vec3(lum * vig);
    outputEffect(col, 1.0, screenUv());
}
