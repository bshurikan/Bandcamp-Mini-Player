// Tetrominos — Kali · https://www.shadertoy.com/view/XllGDj
// Black keyed over cover; blocks stay opaque. Constant speed (no acceleration).

#define TET_SPEED 2.0
#define TET_HALF_PI 1.57079632679

mat2 tet_rot2D(float a) {
    return mat2(cos(a), sin(a), -sin(a), cos(a));
}

vec3 tet_blockhmap(vec2 p, vec4 pos, vec4 c, float type, float rot) {
    p = (p - pos.xy) * tet_rot2D(rot * TET_HALF_PI) + pos.xy;
    vec4 rpos = vec4(p, p) - pos;
    vec2 d1 = abs(rpos.xy - c.xy) - abs(c.xy);
    float h1 = max(0.0, -min(max(d1.x, d1.y), 0.0));
    float i1 = 1.0 - sign(length(max(vec2(0.0), d1 + 0.05)));
    float s1 = 1.0 - sign(length(max(vec2(0.0), d1 + 0.01)));
    vec2 d2 = abs(rpos.zw - c.zw) - abs(c.zw);
    float h2 = max(0.0, -min(max(d2.x, d2.y), 0.0));
    float i2 = 1.0 - sign(length(max(vec2(0.0), d2 + 0.05)));
    float s2 = 1.0 - sign(length(max(vec2(0.0), d2 + 0.01)));
    float cent = 1.0;
    if (type > 1.5) {
        float yy = type > 2.5 ? 0.0 : 0.2;
        vec2 d3 = abs(rpos.xy - vec2(0.3, yy)) - vec2(0.1, 0.2);
        float h3 = max(0.0, -min(max(d3.x, d3.y), 0.0));
        float i3 = 1.0 - sign(length(max(vec2(0.0), d3 + 0.05)));
        float s3 = 1.0 - sign(length(max(vec2(0.0), d3 + 0.01)));
        h1 = max(h1, h3);
        i1 = max(i1, i3);
        s1 = max(s1, s3);
    }
    rpos -= 0.2;
    if (type > 0.5 && type < 1.5 && max(abs(rpos.x), abs(rpos.y)) < 0.07) {
        cent = -1.0;
        if (max(abs(rpos.x), abs(rpos.y)) < 0.03) {
            s1 = s2 = 0.0;
        }
    }
    return vec3(max(h1, h2) / 0.1 * cent, max(i1, i2) - max(0.0, -cent), max(s1, s2));
}

vec3 tet_draw(vec2 p, vec4 pos, vec4 c, vec3 color, float type, float rot) {
    vec2 d = vec2(0.0, 0.0001);
    vec3 pi = tet_blockhmap(p + d.yx, pos, c, type, rot);
    vec3 n = normalize(
        cross(
            vec3(d.y, 0.0, pi.x - tet_blockhmap(p - d.yx, pos, c, type, rot).x),
            vec3(0.0, d.y, tet_blockhmap(p + d.xy, pos, c, type, rot).x - tet_blockhmap(p - d.xy, pos, c, type, rot).x)
        )
    );

    float l = max(0.0, dot(n, normalize(vec3(0.5, 1.0, 0.0)))) * 1.6;
    l += max(0.0, dot(n, normalize(vec3(-1.0, -0.5, 0.0)))) * 0.4;
    vec3 bisel = l * pi.z * (1.0 - pi.y) * color;
    return color * pi.y + mix(vec3(length(bisel)), bisel, 0.65) * 1.5;
}

vec3 tet_block(vec2 p, vec2 pos, float wich, float rot) {
    vec4 pp = vec4(0.0);
    vec4 c = vec4(0.0);
    float type = 1.0;
    vec3 color = vec3(0.0);

    float f = step(abs(wich - 1.0), 0.1);
    pp = mix(pp, vec4(-0.2, -0.2, 0.0, 0.0), f);
    c = mix(c, vec4(0.2, 0.2, 0.0, 0.0), f);
    color = mix(color, vec3(0.0, 70.0, 200.0) / 256.0, f);
    type = mix(type, 1.0, f);
    f = step(abs(wich - 2.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.0, 0.0, 0.0), f);
    c = mix(c, vec4(0.4, 0.1, 0.0, 0.0), f);
    color = mix(color, vec3(1.0, 0.0, 0.0), f);
    type = mix(type, 0.0, f);
    f = step(abs(wich - 3.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.2, 0.2, 0.2), f);
    c = mix(c, vec4(0.3, 0.1, 0.1, 0.2), f);
    color = mix(color, vec3(50.0, 200.0, 0.0) / 256.0, f);
    type = mix(type, 0.0, f);
    f = step(abs(wich - 4.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.0, 0.4, 0.0), f);
    c = mix(c, vec4(0.3, 0.1, 0.1, 0.2), f);
    color = mix(color, vec3(220.0, 0.0, 180.0) / 256.0, f);
    type = mix(type, 0.0, f);
    f = step(abs(wich - 5.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.0, 0.0, 0.0), f);
    c = mix(c, vec4(0.3, 0.1, 0.1, 0.2), f);
    color = mix(color, vec3(220.0, 200.0, 0.0) / 256.0, f);
    type = mix(type, 0.0, f);
    f = step(abs(wich - 6.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.0, 0.2, 0.2), f);
    c = mix(c, vec4(0.2, 0.1, 0.2, 0.1), f);
    color = mix(color, vec3(0.0, 180.0, 150.0) / 256.0, f);
    type = mix(type, 2.0, f);
    f = step(abs(wich - 7.0), 0.1);
    pp = mix(pp, vec4(0.0, 0.2, 0.2, 0.0), f);
    c = mix(c, vec4(0.2, 0.1, 0.2, 0.1), f);
    color = mix(color, vec3(250.0, 150.0, 0.0) / 256.0, f);
    type = mix(type, 3.0, f);

    return tet_draw(p, vec4(pos, pos) + pp, c, color, type, rot);
}

vec4 tet_getblock(float i) {
    vec4 pie = vec4(0.0);
    pie = vec4(0.2, 0.2, 1.0, 0.0) * max(0.0, 1.0 - i);
    pie += vec4(0.4, 0.0, 2.0, 0.0) * max(0.0, 1.0 - abs(1.0 - i));
    pie += vec4(0.4, 0.0, 3.0, 0.0) * max(0.0, 1.0 - abs(2.0 - i));
    pie += vec4(1.2, 0.0, 4.0, 0.0) * max(0.0, 1.0 - abs(3.0 - i));
    pie += vec4(2.2, 0.2, 1.0, 0.0) * max(0.0, 1.0 - abs(4.0 - i));
    pie += vec4(2.0, 0.0, 2.0, 1.0) * max(0.0, 1.0 - abs(5.0 - i));
    pie += vec4(1.2, 0.2, 6.0, 0.0) * max(0.0, 1.0 - abs(6.0 - i));
    pie += vec4(2.4, 0.0, 2.0, 0.0) * max(0.0, 1.0 - abs(7.0 - i));
    pie += vec4(1.2, 0.0, 7.0, 1.0) * max(0.0, 1.0 - abs(8.0 - i));
    pie += vec4(0.0, 0.4, 5.0, 0.0) * max(0.0, 1.0 - abs(9.0 - i));
    pie += vec4(3.4, 0.2, 1.0, 0.0) * max(0.0, 1.0 - abs(10.0 - i));
    pie += vec4(2.4, 0.0, 3.0, 0.0) * max(0.0, 1.0 - abs(11.0 - i));
    pie += vec4(3.6, 0.6, 4.0, 2.0) * max(0.0, 1.0 - abs(12.0 - i));
    pie += vec4(2.0, 0.4, 5.0, 0.0) * max(0.0, 1.0 - abs(13.0 - i));
    pie += vec4(1.6, 0.8, 1.0, 0.0) * max(0.0, 1.0 - abs(14.0 - i));
    pie += vec4(2.2, 1.2, 4.0, 3.0) * max(0.0, 1.0 - abs(15.0 - i));
    pie += vec4(2.6, 1.0, 6.0, 3.0) * max(0.0, 1.0 - abs(16.0 - i));
    pie += vec4(2.6, 1.2, 7.0, 3.0) * max(0.0, 1.0 - abs(17.0 - i));
    pie += vec4(3.4, 1.4, 2.0, 3.0) * max(0.0, 1.0 - abs(18.0 - i));
    pie += vec4(3.2, 0.8, 1.0, 0.0) * max(0.0, 1.0 - abs(19.0 - i));
    pie += vec4(1.0, 1.0, 3.0, 3.0) * max(0.0, 1.0 - abs(20.0 - i));
    pie += vec4(0.2, 0.6, 4.0, 0.0) * max(0.0, 1.0 - abs(21.0 - i));
    pie += vec4(1.0, 0.4, 2.0, 1.0) * max(0.0, 1.0 - abs(22.0 - i));
    pie += vec4(0.2, 0.8, 6.0, 0.0) * max(0.0, 1.0 - abs(23.0 - i));
    pie += vec4(1.6, 0.8, 7.0, 0.0) * max(0.0, 1.0 - abs(24.0 - i));
    pie += vec4(3.4, 1.2, 4.0, 2.0) * max(0.0, 1.0 - abs(25.0 - i));
    pie += vec4(0.4, 1.2, 2.0, 0.0) * max(0.0, 1.0 - abs(26.0 - i));
    pie += vec4(1.6, 1.0, 5.0, 1.0) * max(0.0, 1.0 - abs(27.0 - i));
    pie += vec4(0.2, 0.6, 7.0, 1.0) * max(0.0, 1.0 - abs(28.0 - i));
    pie += vec4(2.4, 1.2, 3.0, 2.0) * max(0.0, 1.0 - abs(29.0 - i));
    pie += vec4(3.4, 1.8, 1.0, 2.0) * max(0.0, 1.0 - abs(30.0 - i));
    pie += vec4(1.8, 1.2, 4.0, 1.0) * max(0.0, 1.0 - abs(31.0 - i));
    pie += vec4(1.4, 1.2, 6.0, 1.0) * max(0.0, 1.0 - abs(32.0 - i));
    pie += vec4(3.2, 1.6, 3.0, 3.0) * max(0.0, 1.0 - abs(33.0 - i));
    pie += vec4(0.6, 1.6, 4.0, 2.0) * max(0.0, 1.0 - abs(34.0 - i));
    pie += vec4(1.0, 1.4, 7.0, 2.0) * max(0.0, 1.0 - abs(35.0 - i));
    pie += vec4(2.4, 2.0, 1.0, 2.0) * max(0.0, 1.0 - abs(36.0 - i));
    pie += vec4(1.0, 2.0, 5.0, 2.0) * max(0.0, 1.0 - abs(37.0 - i));
    pie += vec4(1.6, 1.8, 3.0, 2.0) * max(0.0, 1.0 - abs(38.0 - i));
    pie += vec4(2.6, 1.2, 6.0, 1.0) * max(0.0, 1.0 - abs(39.0 - i));
    pie += vec4(3.2, 1.8, 4.0, 2.0) * max(0.0, 1.0 - abs(40.0 - i));
    pie += vec4(1.6, 1.8, 2.0, 0.0) * max(0.0, 1.0 - abs(41.0 - i));
    pie += vec4(3.0, 2.0, 4.0, 2.0) * max(0.0, 1.0 - abs(42.0 - i));
    pie += vec4(3.6, 2.0, 5.0, 2.0) * max(0.0, 1.0 - abs(43.0 - i));
    pie += vec4(0.2, 1.8, 1.0, 0.0) * max(0.0, 1.0 - abs(44.0 - i));
    return pie;
}

void main() {
    vec2 fragCoord = shadertoyFragCoord();
    vec2 uv = fragCoord.xy / iResolution.xy;
    vec3 col = vec3(0.0);

    float spd = TET_SPEED;
    // Constant speed — original multiplies by (1. + iTime * acceleration).
    float ti = (iTime * playAmt() + 5.0 / spd) * spd;
    float t = abs(55.0 - mod(ti, 110.0));

    if (mod(ti, 330.0) > 110.0) {
        uv.x = 1.0 - uv.x;
    }
    if (mod(ti, 330.0) > 220.0) {
        uv.y = 1.0 - uv.y;
    }

    uv.x *= iResolution.x / iResolution.y;
    uv *= vec2(2.026, 2.0);

    for (int i = 0; i < 45; i++) {
        vec4 pie = tet_getblock(float(i)) + vec4(0.0, max(0.0, t - 48.0 + float(i)), 0.0, 0.0);
        if (distance(uv, pie.xy) < 0.85) {
            col += tet_block(uv, pie.xy, pie.z, pie.w);
        }
    }

    col = clamp(col, 0.0, 1.0);
    float mask = smoothstep(0.02, 0.07, max(col.r, max(col.g, col.b)));
    float mixAmt = 0.32 + 0.08 * energyAmt();
    outputLayer(col, mask * clamp(mixAmt, 0.0, 1.0));
}
