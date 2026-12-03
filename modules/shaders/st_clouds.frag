// 2D Clouds — Jeff "drift" Symons · shadertoy.com/view/4tdSWr
// Ported via seanbaxter/shaders (Shadertoy mirror) · overlay wisps over cover art

#define ST_CLOUD_SCALE 1.1
#define ST_CLOUD_DARK 0.5
#define ST_CLOUD_LIGHT 0.3
#define ST_CLOUD_COVER 0.6
#define ST_CLOUD_ALPHA 8.0
#define ST_CLOUD_M mat2(1.6, 1.2, -1.2, 1.6)

vec2 st_cloud_hash(vec2 p) {
    p = vec2(dot(p, vec2(127.1, 311.7)), dot(p, vec2(269.5, 183.3)));
    return -1.0 + 2.0 * fract(sin(p) * 43758.5453123);
}

float st_cloud_noise(vec2 p) {
    const float K1 = 0.366025404;
    const float K2 = 0.211324865;
    vec2 i = floor(p + (p.x + p.y) * K1);
    vec2 a = p - i + (i.x + i.y) * K2;
    vec2 o = (a.x > a.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
    vec2 b = a - o + K2;
    vec2 c = a - 1.0 + 2.0 * K2;
    vec3 h = max(0.5 - vec3(dot(a, a), dot(b, b), dot(c, c)), 0.0);
    vec3 n = h * h * h * h * vec3(
        dot(a, st_cloud_hash(i + 0.0)),
        dot(b, st_cloud_hash(i + o)),
        dot(c, st_cloud_hash(i + 1.0))
    );
    return dot(n, vec3(70.0));
}

float st_cloud_fbm(vec2 n) {
    float total = 0.0;
    float amplitude = 0.1;
    vec2 p = n;
    for (int i = 0; i < 7; i++) {
        total += st_cloud_noise(p) * amplitude;
        p = ST_CLOUD_M * p;
        amplitude *= 0.4;
    }
    return total;
}

void main() {
    vec2 uv = screenUv();
    vec2 p = uv;
    vec2 adjust = vec2(iResolution.x / iResolution.y, 1.0);
    vec2 uvA = p * adjust;
    float q = st_cloud_fbm(uvA * ST_CLOUD_SCALE * 0.5);

    float time = iTime * 0.03 * playAmt();

    float r = 0.0;
    vec2 uvR = uvA * ST_CLOUD_SCALE;
    uvR -= q - time;
    float weight = 0.8;
    for (int i = 0; i < 8; i++) {
        r += abs(weight * st_cloud_noise(uvR));
        uvR = ST_CLOUD_M * uvR + time;
        weight *= 0.7;
    }

    float f = 0.0;
    vec2 uvF = uvA * ST_CLOUD_SCALE;
    uvF -= q - time;
    weight = 0.7;
    for (int i = 0; i < 8; i++) {
        f += weight * st_cloud_noise(uvF);
        uvF = ST_CLOUD_M * uvF + time;
        weight *= 0.6;
    }
    f *= r + f;

    float c = 0.0;
    float t2 = iTime * 0.03 * playAmt() * 2.0;
    vec2 uvC = uvA * ST_CLOUD_SCALE * 2.0;
    uvC -= q - t2;
    weight = 0.4;
    for (int i = 0; i < 7; i++) {
        c += weight * st_cloud_noise(uvC);
        uvC = ST_CLOUD_M * uvC + t2;
        weight *= 0.6;
    }

    float c1 = 0.0;
    float t3 = iTime * 0.03 * playAmt() * 3.0;
    vec2 uvC1 = uvA * ST_CLOUD_SCALE * 3.0;
    uvC1 -= q - t3;
    weight = 0.4;
    for (int i = 0; i < 7; i++) {
        c1 += abs(weight * st_cloud_noise(uvC1));
        uvC1 = ST_CLOUD_M * uvC1 + t3;
        weight *= 0.6;
    }
    c += c1;

    f = ST_CLOUD_COVER + ST_CLOUD_ALPHA * f * r;
    float density = clamp(f + c, 0.0, 1.0);
    vec3 col = vec3(1.05, 1.05, 0.95) * (ST_CLOUD_DARK + ST_CLOUD_LIGHT * c);
    col = mix(vec3(0.78, 0.84, 0.92), col, density);
    float alpha = smoothstep(0.18, 0.82, density) * (0.36 + energyAmt() * 0.12);
    outputEffect(col, alpha, uv);
}
