// Snow (as shown in Sweden) — Emil · shadertoy.com/view/Mdt3Df
// Ported via grigM/ISF-shaders-collection · overlay (organic drifting flakes)

void main() {
    vec2 uv = screenUv();
    vec2 fc = shadertoyFragCoord();
    float t = iTime * playAmt();

    float snow = 0.0;
    for (int k = 0; k < 6; k++) {
        for (int i = 0; i < 12; i++) {
            float fi = max(float(i), 1.0);
            float fk = float(k);
            float cellSize = 2.0 + fi * 3.0;
            float downSpeed = 0.3 + (sin(t * 0.4 + fk + fi * 20.0) + 1.0) * 0.00008;
            vec2 uvSnow = (fc / iResolution.x) + vec2(
                0.01 * sin((t + fk * 6185.0) * 0.6 + fi) * (5.0 / fi),
                downSpeed * (t + fk * 1352.0) * (1.0 / fi)
            );
            vec2 uvStep = (ceil(uvSnow * cellSize - vec2(0.5)) / cellSize);
            float x = fract(sin(dot(uvStep, vec2(12.9898 + fk * 12.0, 78.233 + fk * 315.156))) * 43758.5453 + fk * 12.0) - 0.5;
            float y = fract(sin(dot(uvStep, vec2(62.2364 + fk * 23.0, 94.674 + fk * 95.0))) * 62159.8432 + fk * 12.0) - 0.5;
            float randomMag1 = sin(t * 2.5) * 0.7 / cellSize;
            float randomMag2 = cos(t * 2.5) * 0.7 / cellSize;
            vec2 flakeCenter = uvStep + vec2(x * sin(y), y) * randomMag1 + vec2(y, x) * randomMag2;
            float d = 5.0 * distance(flakeCenter, uvSnow);
            float omiVal = fract(sin(dot(uvStep, vec2(32.4691, 94.615))) * 31572.1684);
            if (omiVal < 0.08) {
                snow += (x + 1.0) * 0.4 * clamp(1.9 - d * (15.0 + x * 6.3) * (cellSize / 1.4), 0.0, 1.0);
            }
        }
    }

    snow = clamp(snow * 1.35, 0.0, 1.0);
    vec3 col = vec3(0.92, 0.96, 1.0) * snow;
    float alpha = clamp(snow * (0.72 + energyAmt() * 0.18), 0.0, 0.94);
    outputEffect(col, alpha, uv);
}
