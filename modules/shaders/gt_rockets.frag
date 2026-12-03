// GT Rockets — rockets + bursts overlay (Ghostty fireworks-rockets · shadertoy.com/view/4dBGRw)

vec3 gt_barberpole(vec2 pos, vec2 rocketpos) {
    float d = (pos.x - rocketpos.x) + (pos.y - rocketpos.y);
    vec3 col = vec3(1.0);
    d = mod(d * 20.0, 2.0);
    if (d > 1.0) {
        col = vec3(1.0, 0.0, 0.0);
    }
    return col;
}

vec3 gt_rocket(vec2 pos, vec2 rocketpos) {
    vec3 col = vec3(0.0);
    float f;
    float absx = abs(rocketpos.x - pos.x);
    float absy = abs(rocketpos.y - pos.y);
    if (absx < 0.01 && absy < 0.22) {
        col = vec3(1.0, 0.5, 0.5);
    }
    if (absx < 0.05 && absy < 0.15) {
        col = gt_barberpole(pos, rocketpos);
    }
    float pointw = (rocketpos.y - pos.y - 0.25) * -0.7;
    if ((rocketpos.y - pos.y) > 0.1) {
        f = smoothstep(pointw - 0.001, pointw + 0.001, absx);
        col = mix(vec3(1.0, 0.0, 0.0), col, f);
    }
    f = -0.5 + smoothstep(-0.05, 0.05, rocketpos.x - pos.x);
    col *= 0.7 + f;
    return col;
}

float gt_rand(float val, float seed) {
    return cos(val * sin(val * seed) * seed);
}

float gt_dist2(vec2 a, vec2 b) {
    return dot(a - b, a - b);
}

mat2 gt_rr = mat2(cos(1.0), -sin(1.0), sin(1.0), cos(1.0));

vec3 gt_drawParticles(vec2 pos, vec3 particolor, float time, vec2 cpos, float seed, float timelength) {
    vec3 col = vec3(0.0);
    vec2 pp = vec2(1.0, 0.0);
    for (float i = 1.0; i <= 128.0; i++) {
        float d = gt_rand(i, seed);
        float fade = (i / 128.0) * time;
        vec2 particpos = cpos + time * pp * d;
        pp = gt_rr * pp;
        col = mix(particolor / max(fade, 0.001), col, smoothstep(0.0, 0.0001, gt_dist2(particpos, pos)));
    }
    col *= smoothstep(0.0, 1.0, (timelength - time) / timelength);
    return col;
}

vec3 gt_drawFireworks(float time, vec2 uv, vec3 particolor, float seed) {
    const float timeoffset = 2.0;
    vec3 col = vec3(0.0);
    if (time <= 0.0) {
        return col;
    }
    if (mod(time, 6.0) > timeoffset) {
        col = gt_drawParticles(
            uv,
            particolor,
            mod(time, 6.0) - timeoffset,
            vec2(gt_rand(ceil(time / 6.0), seed), -0.5),
            ceil(time / 6.0),
            seed
        );
    } else {
        col = gt_rocket(
            uv * 3.0,
            vec2(3.0 * gt_rand(ceil(time / 6.0), seed), 3.0 * (-0.5 + (timeoffset - mod(time, 6.0))))
        );
    }
    return col;
}

void main() {
    vec2 uv = screenUv();
    vec2 p = gtAspectCoord(uv);
    p.y = -p.y;
    float t = iTime * playAmt();
    vec3 col = vec3(0.0);
    col += gt_drawFireworks(t, p, vec3(1.0, 0.1, 0.1), 1.0);
    col += gt_drawFireworks(t - 2.0, p, vec3(0.0, 1.0, 0.5), 2.0);
    col += gt_drawFireworks(t - 4.0, p, vec3(1.0, 1.0, 0.1), 3.0);
    float alpha = clamp(length(col) * 0.42, 0.0, 0.88);
    outputEffect(col, alpha, uv);
}
