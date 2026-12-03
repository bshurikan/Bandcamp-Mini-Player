// GT Mist — soft drifting fog over cover art (simplified from Ghostty mnoise.glsl)

void main() {
    vec2 uv = screenUv();
    float t = iTime * 0.085 * playAmt();
    vec2 p = uv * vec2(2.8, 2.2) + vec2(t * 0.24, t * 0.32);
    float n = fbm(p);
    float n2 = fbm(p * 2.1 + vec2(4.1, 1.7) + t * 0.16);
    float mist = smoothstep(0.28, 0.92, n * 0.65 + n2 * 0.55);
    vec3 col = mix(vec3(0.62, 0.72, 0.88), vec3(0.94, 0.97, 1.0), mist);
    float alpha = mist * (0.34 + energyAmt() * 0.14);
    outputEffect(col, alpha, uv);
}
