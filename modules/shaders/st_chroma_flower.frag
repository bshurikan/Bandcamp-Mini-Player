// Chroma Flower — https://www.shadertoy.com/view/4fcBR7
// Additive overlay: black empty → glow over cover.

const float CF_PI = 3.1415926535;
const float CF_TAU = 2.0 * CF_PI;

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    float t = iTime * playAmt();

    vec2 uv = (fragCoord - 0.5 * iResolution.xy) / min(iResolution.x, iResolution.y);
    uv *= 2.5;

    float phi = mod(atan(uv.y, uv.x) / CF_TAU + 1.0, 1.0);
    float theta = atan(uv.y + uv.x / 3.0, uv.x);
    theta = theta / 4.0 + sin(cos(theta + t * 0.2) + t * 0.707) + t * 0.33;

    float sd = abs(length(uv + uv.yy * 0.04) - 1.0 + 0.1 * sin(uv.x + t * 0.2))
        - (0.021 + 0.03 * pow(cos(10.0 * theta), 2.0));

    const vec3 A = vec3(1.0, 0.0, 0.0);
    const vec3 B = vec3(1.0, 0.9, 0.0);
    const vec3 X = vec3(0.0, 0.0, 1.0);
    const vec3 Y = vec3(0.0, 0.9, 0.0);

    vec3 colour;
    if (phi < 0.25) {
        colour = mix(A, X, smoothstep(0.05, 0.20, phi));
    } else if (phi < 0.5) {
        colour = mix(X, Y, smoothstep(0.30, 0.45, phi));
    } else if (phi < 0.75) {
        colour = mix(Y, B, smoothstep(0.55, 0.70, phi));
    } else {
        colour = mix(B, A, smoothstep(0.80, 0.95, phi));
    }
    colour = mix(colour, vec3(1.0), smoothstep(0.0, 0.11, abs(sd)));
    colour = colour * exp(-sd * 26.0);

    float a = clamp(max(colour.r, max(colour.g, colour.b)), 0.0, 1.0);
    a *= 0.85 + 0.15 * energyAmt();
    outputEffect(colour, a, screenUv());
}
