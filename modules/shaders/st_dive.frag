// Geometry Dive — Dive Into Music 1.03 (cst3zl), mono look
// Fork of "Dive into geometry" by Deep4 (Ddc3zs)
// Dust + light ring; FFT bands approximated for motion (no sound texture).

#define DIM_PI 3.14159265359

float dim_animTime;
vec4 dim_fft;
vec4 dim_ffts;

void dim_compressFft() {
    // Approximate bass / speech / presence / brilliance from playback energy.
    float e = energyAmt();
    float t = dim_animTime;
    float bass = smoothstep(0.72, 1.05, e) * (0.65 + 0.35 * sin(t * 3.1));
    dim_fft = vec4(0.0);
    dim_ffts = vec4(0.0);
    dim_fft.x = step(0.91, bass); // hard bass kick proxy
    dim_ffts.x = e * (0.40 + 0.60 * (0.5 + 0.5 * sin(t * 1.27 + 0.2)));
    dim_ffts.y = e * (0.40 + 0.60 * (0.5 + 0.5 * sin(t * 1.71 + 1.1)));
    dim_ffts.z = e * (0.40 + 0.60 * (0.5 + 0.5 * sin(t * 2.23 + 2.0)));
    dim_fft.z = e * (0.45 + 0.55 * (0.5 + 0.5 * sin(t * 0.93)));
    dim_fft.w = clamp(e * e, 0.0, 1.0);
    dim_fft.y = (dim_ffts.x + dim_ffts.y + dim_ffts.z) * 0.333333;
    dim_ffts.w = clamp(dot(dim_fft, vec4(1.0)) * 0.25, 0.0, 1.0);
}

float dim_hash21(vec2 p) {
    p = fract(p * vec2(13.81, 741.76));
    p += dot(p, p + 42.23);
    return fract(p.x * p.y);
}

mat2 dim_rotM(float deg) {
    deg /= 180.0 / DIM_PI;
    return mat2(cos(deg), -sin(deg), sin(deg), cos(deg));
}

float dim_particle(vec2 p) {
    return smoothstep(0.1, 0.0, length(p)) * smoothstep(0.1, 0.06, length(p - vec2(0.0, 0.02)));
}

float dim_dustLayer(vec2 p) {
    float id = dim_hash21(floor(p));
    return smoothstep(0.0, 1.0, id)
        * dim_particle(
            (fract(p) - vec2(0.5 + 0.4 * cos(id * dim_animTime), 0.5 + 0.4 * sin(0.8 * id * dim_animTime)))
                * dim_rotM(id * 360.0)
                / vec2(cos(0.5 * id * dim_animTime), 1.0)
        );
}

vec3 dim_Field(vec3 Pos) {
    Pos *= 0.1;
    float f = 0.1;
    for (int i = 0; i < 5; ++i) {
        Pos = (Pos.yzx * mat3(0.8, 0.6, 0.0, -0.6, 0.8, 0.0, 0.0, 0.0, 1.0))
            + vec3(0.123, 0.456, 0.789) * float(i);
        Pos = (abs(fract(Pos) - 0.5)) * 2.0;
        f *= 2.0;
    }
    Pos *= Pos;
    return sqrt(Pos + Pos.yzx) / f + 0.0001;
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 uv = (2.0 * fragCoord - iResolution.xy) / max(iResolution.x, iResolution.y);
    float d2 = uv.x * uv.x + uv.y * uv.y;
    dim_animTime = 2.133333 * iTime * playAmt();

    vec3 col = vec3(0.0);
    float aFrac;
    float amp = 0.0;
    dim_compressFft();

    vec3 Position = vec3(0.5, 0.8, 0.5 * dim_animTime + 0.4 * dim_fft.w * dim_fft.w * dim_fft.w);
    vec3 Direction = vec3((1.0 - 0.5 * cos(dim_animTime / 16.0)) * uv, 1.0);

    for (float n = 0.0; n < 4.0; n++) {
        aFrac = fract(-0.05 * dim_animTime + 0.25 * n) - 0.03 * dim_fft.w * dim_fft.w * dim_fft.w;
        amp += 1.4 * (0.2 + 0.8 * dim_fft.z)
            * dim_dustLayer((uv + n * vec2(0.1, 0.05)) * 25.0 * aFrac)
            * smoothstep(1.0, 0.33, aFrac);
    }
    amp *= (0.7 + 0.5 * length(uv));

    for (int i = 0; i < 50; ++i) {
        vec3 f2 = dim_Field(Position);
        Position += Direction * min(min(f2.x, f2.y), f2.z);
        col += float(50 - i) / (f2 + 0.005);
    }
    col = vec3(1.0 - 1.0 / (1.0 + col * (-0.06 / 2500.0)));
    col *= col;

    // Monochrome — simulated bands drive motion only.
    float bright = 0.5 * amp + 3.0 * col.r;
    float eye = clamp(
        0.015 / abs(d2 - 0.04 * (0.5 + dim_ffts.w)) * (0.1 + 0.9 * dim_fft.x),
        0.0,
        1.0
    );
    bright += 0.10 * eye / max(bright, 0.08);
    bright = pow(clamp(bright * 1.22, 0.0, 1.0), 0.88);
    col = vec3(bright);

    float mixAmt = smoothstep(0.015, 0.22, bright) * (0.62 + 0.10 * energyAmt());
    outputLayer(col, clamp(mixAmt, 0.0, 1.0));
}
