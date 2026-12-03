// GT Bloom — additive glow overlay (reads cover for bright areas; cover stays native underneath).
// Ghostty bloom.glsl — qwerasd205 · github.com/hackr-sh/ghostty-shaders

const vec3 GT_SAMPLES[24] = vec3[](
    vec3(0.169376, 0.985551, 1.0),
    vec3(-1.333071, 0.472146, 0.707107),
    vec3(-0.846439, -1.511139, 0.577350),
    vec3(1.554156, -1.258809, 0.5),
    vec3(1.681364, 1.474115, 0.447214),
    vec3(-1.279516, 2.088741, 0.408248),
    vec3(-2.457585, -0.979937, 0.377964),
    vec3(0.587464, -2.766746, 0.353553),
    vec3(2.997716, 0.117049, 0.333333),
    vec3(0.413608, 3.135112, 0.316228),
    vec3(-3.167150, 0.984460, 0.301511),
    vec3(-1.573671, -3.086026, 0.288675),
    vec3(2.888203, -2.158306, 0.277350),
    vec3(2.715078, 2.574559, 0.267261),
    vec3(-2.150407, 3.221141, 0.258199),
    vec3(-3.654886, -1.625364, 0.25),
    vec3(1.013078, -3.996708, 0.242536),
    vec3(4.229724, 0.330814, 0.235702),
    vec3(0.401078, 4.340407, 0.229416),
    vec3(-4.319125, 1.159812, 0.223607),
    vec3(-1.920904, -4.160544, 0.218218),
    vec3(3.863912, -2.658981, 0.213201),
    vec3(3.348623, 3.433180, 0.208514),
    vec3(-2.876973, 3.965227, 0.204124)
);

float gt_lum(vec4 c) {
    return 0.299 * c.r + 0.587 * c.g + 0.114 * c.b;
}

void main() {
    vec2 uv = screenUv();
    vec2 step = vec2(1.414) / iResolution.xy;
    float boost = 0.12 + energyAmt() * 0.08;
    vec3 bloomAdd = vec3(0.0);
    for (int i = 0; i < 24; i++) {
        vec3 s = GT_SAMPLES[i];
        vec4 c = texture(iChannel0, uv + s.xy * step);
        float l = gt_lum(c);
        if (l > 0.2) {
            bloomAdd += l * s.z * c.rgb * boost;
        }
    }
    float alpha = clamp(length(bloomAdd) * 1.6, 0.0, 0.65);
    outputEffect(bloomAdd, alpha, uv);
}
