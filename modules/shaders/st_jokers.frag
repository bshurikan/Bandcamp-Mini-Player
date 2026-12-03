// Jokers — Balatro-style paint spin background
// Original by localthunk (https://www.playbalatro.com)
// https://www.shadertoy.com/view/XXtBRr

#define JK_SPIN_ROTATION -2.0
#define JK_SPIN_SPEED 7.0
#define JK_OFFSET vec2(0.0)
#define JK_COLOUR_1 vec4(0.871, 0.267, 0.231, 1.0)
#define JK_COLOUR_2 vec4(0.0, 0.42, 0.706, 1.0)
#define JK_COLOUR_3 vec4(0.086, 0.137, 0.145, 1.0)
#define JK_CONTRAST 3.5
#define JK_LIGHTING 0.4
#define JK_SPIN_AMOUNT 0.25
#define JK_PIXEL_FILTER 745.0
#define JK_SPIN_EASE 1.0

vec4 jk_effect(vec2 screenSize, vec2 screen_coords, float t) {
    float pixel_size = length(screenSize.xy) / JK_PIXEL_FILTER;
    vec2 uv = (floor(screen_coords.xy * (1.0 / pixel_size)) * pixel_size - 0.5 * screenSize.xy)
        / length(screenSize.xy)
        - JK_OFFSET;
    float uv_len = length(uv);

    // IS_ROTATE is false in the original — fixed base angle, motion from SPIN_SPEED below.
    float speed = (JK_SPIN_ROTATION * JK_SPIN_EASE * 0.2) + 302.2;
    float new_pixel_angle = atan(uv.y, uv.x) + speed
        - JK_SPIN_EASE * 20.0 * (1.0 * JK_SPIN_AMOUNT * uv_len + (1.0 - 1.0 * JK_SPIN_AMOUNT));
    vec2 mid = (screenSize.xy / length(screenSize.xy)) / 2.0;
    uv = vec2(uv_len * cos(new_pixel_angle) + mid.x, uv_len * sin(new_pixel_angle) + mid.y) - mid;

    uv *= 30.0;
    speed = t * JK_SPIN_SPEED;
    vec2 uv2 = vec2(uv.x + uv.y);

    for (int i = 0; i < 5; i++) {
        uv2 += sin(max(uv.x, uv.y)) + uv;
        uv += 0.5
            * vec2(
                cos(5.1123314 + 0.353 * uv2.y + speed * 0.131121),
                sin(uv2.x - 0.113 * speed)
            );
        uv -= 1.0 * cos(uv.x + uv.y) - 1.0 * sin(uv.x * 0.711 - uv.y);
    }

    float contrast_mod = (0.25 * JK_CONTRAST + 0.5 * JK_SPIN_AMOUNT + 1.2);
    float paint_res = min(2.0, max(0.0, length(uv) * (0.035) * contrast_mod));
    float c1p = max(0.0, 1.0 - contrast_mod * abs(1.0 - paint_res));
    float c2p = max(0.0, 1.0 - contrast_mod * abs(paint_res));
    float c3p = 1.0 - min(1.0, c1p + c2p);
    float light = (JK_LIGHTING - 0.2) * max(c1p * 5.0 - 4.0, 0.0)
        + JK_LIGHTING * max(c2p * 5.0 - 4.0, 0.0);
    return (0.3 / JK_CONTRAST) * JK_COLOUR_1
        + (1.0 - 0.3 / JK_CONTRAST)
            * (JK_COLOUR_1 * c1p + JK_COLOUR_2 * c2p + vec4(c3p * JK_COLOUR_3.rgb, c3p * JK_COLOUR_1.a))
        + light;
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 uv = fragCoord / iResolution.xy;
    float t = iTime * playAmt();
    vec4 col = jk_effect(iResolution.xy, uv * iResolution.xy, t);
    vec3 paint = pow(clamp(col.rgb, 0.0, 1.0), vec3(0.88));
    paint *= 1.18 + 0.06 * energyAmt();
    paint = clamp(paint, 0.0, 1.0);
    // Low-res paint only; native cover stays sharp underneath (~55% mix via alpha).
    float mixAmt = 0.35 + 0.08 * energyAmt();
    outputLayer(paint, clamp(mixAmt, 0.0, 1.0));
}
