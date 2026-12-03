// Chrono HUD — https://www.shadertoy.com/view/7c3GDH
// HUD time reactor matrix. Clock uses iDate; animations use animTime = iTime * playAmt().

#define CH_PI  3.14159265359
#define CH_TAU 6.28318530718

// ============================================================
// HUD 时间反应堆矩阵
// ============================================================

const float MODE_DURATION = 7.0;
const int MODE_COUNT = 5;

const int GRID_W = 36;
const int GRID_H = 13;

const int DATE_Y = 8;
const int TIME_Y = 0;

const int DATE_W = 36;
const int TIME_W = 28;

// ============================================================
// 基础工具
// ============================================================

float ch_saturate(float x)
{
    return clamp(x, 0.0, 1.0);
}

float smoother01(float x)
{
    x = ch_saturate(x);

    return x * x * x *
           (
               x * (x * 6.0 - 15.0) +
               10.0
           );
}

float ch_hash11(float p)
{
    p = fract(p * 0.1031);
    p *= p + 33.33;
    p *= p + p;

    return fract(p);
}

vec3 ch_palette(float t)
{
    return 0.55 +
           0.45 *
           cos(
               CH_TAU *
               (
                   vec3(0.02, 0.17, 0.31) +
                   t +
                   vec3(0.00, 0.11, 0.23)
               )
           );
}

// ============================================================
// SDF 图形函数
// ============================================================

float sdSegment(
    vec2 p,
    vec2 a,
    vec2 b
)
{
    vec2 pa = p - a;
    vec2 ba = b - a;

    float denominator =
        max(
            dot(ba, ba),
            0.000001
        );

    float h =
        clamp(
            dot(pa, ba) / denominator,
            0.0,
            1.0
        );

    return length(pa - ba * h);
}

float lineAA(
    vec2 p,
    vec2 a,
    vec2 b,
    float width
)
{
    float distanceValue =
        sdSegment(p, a, b) -
        width;

    float aa =
        fwidth(distanceValue) +
        0.0001;

    return 1.0 -
           smoothstep(
               0.0,
               aa * 1.5,
               distanceValue
           );
}

float ringAA(
    vec2 p,
    float radius,
    float width
)
{
    float distanceValue =
        abs(length(p) - radius) -
        width;

    float aa =
        fwidth(distanceValue) +
        0.0001;

    return 1.0 -
           smoothstep(
               0.0,
               aa * 1.5,
               distanceValue
           );
}

float circleAA(
    vec2 p,
    float radius
)
{
    float distanceValue =
        length(p) -
        radius;

    float aa =
        fwidth(distanceValue) +
        0.0001;

    return 1.0 -
           smoothstep(
               0.0,
               aa * 1.5,
               distanceValue
           );
}

float angleDifference(
    float a,
    float b
)
{
    return abs(
        mod(
            a - b + CH_PI,
            CH_TAU
        ) - CH_PI
    );
}

// ============================================================
// 原创 3×5 数字字体
// ============================================================

int digitRowMask(
    int digit,
    int rowFromTop
)
{
    if (digit == 0)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 5;
        if (rowFromTop == 2) return 5;
        if (rowFromTop == 3) return 5;
        return 7;
    }

    if (digit == 1)
    {
        if (rowFromTop == 0) return 2;
        if (rowFromTop == 1) return 6;
        if (rowFromTop == 2) return 2;
        if (rowFromTop == 3) return 2;
        return 7;
    }

    if (digit == 2)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 1;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 4;
        return 7;
    }

    if (digit == 3)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 1;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 1;
        return 7;
    }

    if (digit == 4)
    {
        if (rowFromTop == 0) return 5;
        if (rowFromTop == 1) return 5;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 1;
        return 1;
    }

    if (digit == 5)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 4;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 1;
        return 7;
    }

    if (digit == 6)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 4;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 5;
        return 7;
    }

    if (digit == 7)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 1;
        if (rowFromTop == 2) return 1;
        if (rowFromTop == 3) return 1;
        return 1;
    }

    if (digit == 8)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 5;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 5;
        return 7;
    }

    if (digit == 9)
    {
        if (rowFromTop == 0) return 7;
        if (rowFromTop == 1) return 5;
        if (rowFromTop == 2) return 7;
        if (rowFromTop == 3) return 1;
        return 7;
    }

    return 0;
}

float digitPixel(
    int digit,
    int x,
    int yFromBottom
)
{
    if (
        x < 0 ||
        x > 2 ||
        yFromBottom < 0 ||
        yFromBottom > 4
    )
    {
        return 0.0;
    }

    int rowFromTop =
        4 - yFromBottom;

    int mask =
        digitRowMask(
            digit,
            rowFromTop
        );

    if (x == 0)
    {
        return float(mask / 4);
    }

    if (x == 1)
    {
        return float((mask / 2) % 2);
    }

    return float(mask % 2);
}

// ============================================================
// 小型 HUD 数值标签
// ============================================================

float renderTinyNumber2(
    vec2 position,
    vec2 origin,
    float scale,
    int value
)
{
    vec2 q =
        (position - origin) /
        scale;

    if (
        q.x < 0.0 ||
        q.x >= 7.0 ||
        q.y < 0.0 ||
        q.y >= 5.0
    )
    {
        return 0.0;
    }

    int digitIndex =
        int(floor(q.x / 4.0));

    if (
        digitIndex < 0 ||
        digitIndex > 1
    )
    {
        return 0.0;
    }

    int localX =
        int(floor(q.x)) -
        digitIndex * 4;

    int localY =
        int(floor(q.y));

    if (localX > 2)
    {
        return 0.0;
    }

    int digit;

    if (digitIndex == 0)
    {
        digit = value / 10;
    }
    else
    {
        digit = value % 10;
    }

    float pixelOn =
        digitPixel(
            digit,
            localX,
            localY
        );

    vec2 pixelPosition =
        fract(q) -
        0.5;

    return
        pixelOn *
        circleAA(
            pixelPosition,
            0.22
        );
}

// ============================================================
// 日期时间解析
// ============================================================

void getCurrentDateTime(
    out int year,
    out int month,
    out int day,
    out int hour,
    out int minute,
    out int second
)
{
    year  = int(iDate.x);
    month = int(iDate.y);
    day   = int(iDate.z);

    int totalSeconds =
        int(
            floor(
                mod(
                    iDate.w,
                    86400.0
                )
            )
        );

    hour =
        (totalSeconds / 3600) %
        24;

    minute =
        (totalSeconds / 60) %
        60;

    second =
        totalSeconds %
        60;
}

int getYearDigit(
    int year,
    int index
)
{
    if (index == 0)
    {
        return (year / 1000) % 10;
    }

    if (index == 1)
    {
        return (year / 100) % 10;
    }

    if (index == 2)
    {
        return (year / 10) % 10;
    }

    return year % 10;
}

// ============================================================
// 日期：YYYY.MM.DD
// ============================================================

float sampleDateGlyph(
    ivec2 cell,
    int year,
    int month,
    int day
)
{
    ivec2 localCell =
        cell -
        ivec2(
            0,
            DATE_Y
        );

    if (
        localCell.x < 0 ||
        localCell.x >= DATE_W ||
        localCell.y < 0 ||
        localCell.y >= 5
    )
    {
        return 0.0;
    }

    int x = localCell.x;
    int y = localCell.y;

    // YYYY
    if (x < 16)
    {
        int digitIndex =
            x / 4;

        int localX =
            x -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit =
            getYearDigit(
                year,
                digitIndex
            );

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    // 第一个点
    if (
        x >= 16 &&
        x < 18
    )
    {
        if (
            x == 16 &&
            y == 0
        )
        {
            return 1.0;
        }

        return 0.0;
    }

    // MM
    if (
        x >= 18 &&
        x < 26
    )
    {
        int offset =
            x - 18;

        int digitIndex =
            offset / 4;

        int localX =
            offset -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit;

        if (digitIndex == 0)
        {
            digit = month / 10;
        }
        else
        {
            digit = month % 10;
        }

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    // 第二个点
    if (
        x >= 26 &&
        x < 28
    )
    {
        if (
            x == 26 &&
            y == 0
        )
        {
            return 1.0;
        }

        return 0.0;
    }

    // DD
    if (
        x >= 28 &&
        x < 36
    )
    {
        int offset =
            x - 28;

        int digitIndex =
            offset / 4;

        int localX =
            offset -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit;

        if (digitIndex == 0)
        {
            digit = day / 10;
        }
        else
        {
            digit = day % 10;
        }

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    return 0.0;
}

// ============================================================
// 时间：HH:MM:SS
// ============================================================

float sampleTimeGlyph(
    ivec2 cell,
    int hour,
    int minute,
    int second
)
{
    ivec2 localCell =
        cell -
        ivec2(
            4,
            TIME_Y
        );

    if (
        localCell.x < 0 ||
        localCell.x >= TIME_W ||
        localCell.y < 0 ||
        localCell.y >= 5
    )
    {
        return 0.0;
    }

    int x = localCell.x;
    int y = localCell.y;

    // HH
    if (x < 8)
    {
        int digitIndex =
            x / 4;

        int localX =
            x -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit;

        if (digitIndex == 0)
        {
            digit = hour / 10;
        }
        else
        {
            digit = hour % 10;
        }

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    // 第一个冒号
    if (
        x >= 8 &&
        x < 10
    )
    {
        if (
            x == 8 &&
            (
                y == 1 ||
                y == 3
            )
        )
        {
            return 1.0;
        }

        return 0.0;
    }

    // MM
    if (
        x >= 10 &&
        x < 18
    )
    {
        int offset =
            x - 10;

        int digitIndex =
            offset / 4;

        int localX =
            offset -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit;

        if (digitIndex == 0)
        {
            digit = minute / 10;
        }
        else
        {
            digit = minute % 10;
        }

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    // 第二个冒号
    if (
        x >= 18 &&
        x < 20
    )
    {
        if (
            x == 18 &&
            (
                y == 1 ||
                y == 3
            )
        )
        {
            return 1.0;
        }

        return 0.0;
    }

    // SS
    if (
        x >= 20 &&
        x < 28
    )
    {
        int offset =
            x - 20;

        int digitIndex =
            offset / 4;

        int localX =
            offset -
            digitIndex * 4;

        if (localX > 2)
        {
            return 0.0;
        }

        int digit;

        if (digitIndex == 0)
        {
            digit = second / 10;
        }
        else
        {
            digit = second % 10;
        }

        return digitPixel(
            digit,
            localX,
            y
        );
    }

    return 0.0;
}

float sampleLayoutGlyph(
    ivec2 cell,
    int year,
    int month,
    int day,
    int hour,
    int minute,
    int second
)
{
    float dateGlyph =
        sampleDateGlyph(
            cell,
            year,
            month,
            day
        );

    float timeGlyph =
        sampleTimeGlyph(
            cell,
            hour,
            minute,
            second
        );

    return max(
        dateGlyph,
        timeGlyph
    );
}

// ============================================================
// 动画相位场
// ============================================================

int wrapMode(int mode)
{
    return int(
        mod(
            float(mode),
            float(MODE_COUNT)
        )
    );
}

float fieldPhase(
    int mode,
    vec2 cellPosition,
    float timeValue
)
{
    vec2 center =
        vec2(
            float(GRID_W),
            float(GRID_H)
        ) * 0.5;

    vec2 offset =
        cellPosition -
        center;

    // 斜向波
    if (mode == 0)
    {
        return CH_TAU *
               (
                   0.10 * timeValue +
                   0.040 * cellPosition.x +
                   0.025 * cellPosition.y
               );
    }

    // 螺旋
    if (mode == 1)
    {
        return atan(
                   offset.y,
                   offset.x
               ) +
               length(offset) * 0.30 -
               timeValue * 1.10;
    }

    // 横向扫描相位
    if (mode == 2)
    {
        return CH_TAU *
               fract(
                   0.15 * timeValue -
                   0.055 * cellPosition.x +
                   0.010 * cellPosition.y
               );
    }

    // 菱形扩散
    if (mode == 3)
    {
        float diamondDistance =
            abs(offset.x) +
            abs(offset.y);

        return CH_TAU *
               (
                   0.075 * timeValue -
                   0.050 * diamondDistance
               );
    }

    // 非线性漂移
    return CH_TAU *
           (
               0.065 * timeValue +
               0.0012 *
               cellPosition.x *
               cellPosition.y +
               0.025 *
               cellPosition.y
           );
}

float getBlendedPhase(
    vec2 cellPosition,
    float timeValue
)
{
    float modeTime =
        timeValue /
        MODE_DURATION;

    int currentMode =
        wrapMode(
            int(
                floor(modeTime)
            )
        );

    int nextMode =
        wrapMode(
            currentMode + 1
        );

    float transition =
        smoother01(
            fract(modeTime)
        );

    float phaseA =
        fieldPhase(
            currentMode,
            cellPosition,
            timeValue
        );

    float phaseB =
        fieldPhase(
            nextMode,
            cellPosition,
            timeValue
        );

    vec2 directionA =
        vec2(
            cos(phaseA),
            sin(phaseA)
        );

    vec2 directionB =
        vec2(
            cos(phaseB),
            sin(phaseB)
        );

    vec2 mixedDirection =
        mix(
            directionA,
            directionB,
            transition
        );

    if (
        dot(
            mixedDirection,
            mixedDirection
        ) < 0.000001
    )
    {
        mixedDirection =
            directionA;
    }

    return atan(
        mixedDirection.y,
        mixedDirection.x
    );
}

// ============================================================
// 单个反应堆单元
// ============================================================

vec3 renderReactorModule(
    vec2 localPosition,
    ivec2 cell,
    float glyphOn,
    float lineType,
    float timeValue
)
{
    vec2 cellPosition =
        vec2(
            float(cell.x),
            float(cell.y)
        );

    float phase =
        getBlendedPhase(
            cellPosition,
            timeValue
        );

    float randomValue =
        ch_hash11(
            cellPosition.x * 31.7 +
            cellPosition.y * 17.9
        );

    vec3 dateAccent =
        vec3(
            0.95,
            0.22,
            1.00
        );

    vec3 timeAccent =
        vec3(
            0.02,
            0.92,
            1.00
        );

    vec3 accentColor =
        mix(
            timeAccent,
            dateAccent,
            lineType
        );

    vec3 dynamicColor =
        ch_palette(
            0.015 * cellPosition.x +
            0.033 * cellPosition.y +
            0.12 *
            sin(timeValue * 0.30)
        );

    vec3 energyColor =
        mix(
            dynamicColor,
            accentColor,
            0.72
        );

    float pulse =
        0.78 +
        0.22 *
        sin(
            timeValue * 1.75 +
            randomValue * CH_TAU
        );

    float secondBeat =
        0.90 +
        0.10 *
        sin(
            fract(iDate.w) *
            CH_TAU
        );

    float intensity =
        mix(
            0.16,
            1.00,
            glyphOn
        ) *
        pulse *
        secondBeat;

    float baseRing =
        ringAA(
            localPosition,
            0.34,
            0.025
        );

    float baseRingGlow =
        ringAA(
            localPosition,
            0.34,
            0.065
        );

    float localAngle =
        atan(
            localPosition.y,
            localPosition.x
        );

    float arcLength =
        mix(
            0.62,
            0.34,
            glyphOn
        );

    float energyArc =
        baseRing *
        (
            1.0 -
            smoothstep(
                arcLength,
                arcLength + 0.16,
                angleDifference(
                    localAngle,
                    phase
                )
            )
        );

    vec2 orbitPoint1 =
        vec2(
            cos(phase),
            sin(phase)
        ) * 0.26;

    float orbitDot1 =
        circleAA(
            localPosition -
            orbitPoint1,
            0.046
        );

    float orbitGlow1 =
        circleAA(
            localPosition -
            orbitPoint1,
            0.105
        );

    float secondPhase =
        phase +
        1.9 +
        0.35 *
        sin(
            timeValue * 0.8 +
            randomValue * 7.0
        );

    vec2 orbitPoint2 =
        vec2(
            cos(secondPhase),
            sin(secondPhase)
        ) * 0.18;

    float orbitDot2 =
        circleAA(
            localPosition -
            orbitPoint2,
            0.032
        );

    float orbitGlow2 =
        circleAA(
            localPosition -
            orbitPoint2,
            0.080
        );

    float energyCore =
        circleAA(
            localPosition,
            0.085
        );

    float energyCoreGlow =
        circleAA(
            localPosition,
            0.19
        );

    float energyBeam =
        lineAA(
            localPosition,
            vec2(0.0),
            orbitPoint1 * 0.85,
            0.013
        );

    vec3 color =
        vec3(0.0);

    color +=
        energyColor *
        baseRing *
        0.32 *
        intensity;

    color +=
        energyColor *
        baseRingGlow *
        0.08 *
        intensity;

    color +=
        accentColor *
        energyArc *
        1.45 *
        intensity;

    color +=
        accentColor *
        orbitDot1 *
        1.20 *
        intensity;

    color +=
        accentColor *
        orbitGlow1 *
        0.15 *
        intensity;

    color +=
        dynamicColor *
        orbitDot2 *
        0.95 *
        intensity;

    color +=
        dynamicColor *
        orbitGlow2 *
        0.10 *
        intensity;

    color +=
        energyColor *
        energyBeam *
        0.48 *
        intensity;

    color +=
        accentColor *
        energyCore *
        1.10 *
        intensity;

    color +=
        accentColor *
        energyCoreGlow *
        0.08 *
        intensity;

    // 非数字模块保持微弱存在感
    color +=
        vec3(
            0.04,
            0.11,
            0.16
        ) *
        baseRing *
        (1.0 - glyphOn) *
        0.15;

    return color;
}

// ============================================================
// 雷达背景
// ============================================================

vec3 renderRadar(
    vec2 position,
    float timeValue
)
{
    vec2 radarPosition =
        position *
        vec2(
            0.78,
            1.0
        );

    float radius =
        length(
            radarPosition
        );

    float angle =
        atan(
            radarPosition.y,
            radarPosition.x
        );

    vec3 radarColor =
        vec3(
            0.02,
            0.65,
            0.90
        );

    vec3 color =
        vec3(0.0);

    // 固定雷达参考圆
    float fixedRings =
        ringAA(
            radarPosition,
            3.5,
            0.025
        ) +
        ringAA(
            radarPosition,
            7.0,
            0.025
        ) +
        ringAA(
            radarPosition,
            10.5,
            0.025
        );

    color +=
        radarColor *
        fixedRings *
        0.055;

    // 扩散环形波纹
    float expandingWaves =
        0.0;

    for (
        int i = 0;
        i < 4;
        i++
    )
    {
        float waveRadius =
            mod(
                timeValue * 1.8 +
                float(i) * 4.0,
                16.0
            );

        float wave =
            1.0 -
            smoothstep(
                0.0,
                0.11,
                abs(
                    radius -
                    waveRadius
                )
            );

        float fade =
            1.0 -
            ch_saturate(
                waveRadius /
                16.0
            );

        expandingWaves +=
            wave *
            fade;
    }

    color +=
        radarColor *
        expandingWaves *
        0.12;

    // 雷达旋转扫描扇形
    float sweepAngle =
        mod(
            -timeValue * 0.55,
            CH_TAU
        );

    float sweepDifference =
        angleDifference(
            angle,
            sweepAngle
        );

    float sweep =
        exp(
            -sweepDifference * 5.0
        ) *
        (
            1.0 -
            smoothstep(
                5.0,
                16.0,
                radius
            )
        );

    color +=
        vec3(
            0.01,
            0.50,
            0.80
        ) *
        sweep *
        0.07;

    // 雷达旋转扫描主线
    vec2 sweepDirection =
        vec2(
            cos(sweepAngle),
            sin(sweepAngle)
        );

    float sweepLine =
        lineAA(
            radarPosition,
            vec2(0.0),
            sweepDirection * 15.0,
            0.025
        );

    color +=
        radarColor *
        sweepLine *
        0.12;

    // 中心十字准星
    float cross =
        lineAA(
            radarPosition,
            vec2(-15.0, 0.0),
            vec2(15.0, 0.0),
            0.012
        ) +
        lineAA(
            radarPosition,
            vec2(0.0, -12.0),
            vec2(0.0, 12.0),
            0.012
        );

    color +=
        radarColor *
        cross *
        0.025;

    return color;
}

// ============================================================
// HUD 切角外框
// ============================================================

float renderHudFrame(
    vec2 position,
    vec2 halfSize,
    float width
)
{
    float cornerSize =
        1.8;

    float frame =
        0.0;

    // 上边
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                -halfSize.x + cornerSize,
                halfSize.y
            ),
            vec2(
                halfSize.x - cornerSize,
                halfSize.y
            ),
            width
        )
    );

    // 下边
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                -halfSize.x + cornerSize,
                -halfSize.y
            ),
            vec2(
                halfSize.x - cornerSize,
                -halfSize.y
            ),
            width
        )
    );

    // 左边
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                -halfSize.x,
                -halfSize.y + cornerSize
            ),
            vec2(
                -halfSize.x,
                halfSize.y - cornerSize
            ),
            width
        )
    );

    // 右边
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                halfSize.x,
                -halfSize.y + cornerSize
            ),
            vec2(
                halfSize.x,
                halfSize.y - cornerSize
            ),
            width
        )
    );

    // 左上切角
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                -halfSize.x,
                halfSize.y - cornerSize
            ),
            vec2(
                -halfSize.x + cornerSize,
                halfSize.y
            ),
            width
        )
    );

    // 右上切角
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                halfSize.x - cornerSize,
                halfSize.y
            ),
            vec2(
                halfSize.x,
                halfSize.y - cornerSize
            ),
            width
        )
    );

    // 左下切角
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                -halfSize.x,
                -halfSize.y + cornerSize
            ),
            vec2(
                -halfSize.x + cornerSize,
                -halfSize.y
            ),
            width
        )
    );

    // 右下切角
    frame = max(
        frame,
        lineAA(
            position,
            vec2(
                halfSize.x - cornerSize,
                -halfSize.y
            ),
            vec2(
                halfSize.x,
                -halfSize.y + cornerSize
            ),
            width
        )
    );

    return frame;
}

// ============================================================
// HUD 刻度线
// ============================================================

float renderHudTicks(
    vec2 position,
    vec2 halfSize
)
{
    float horizontalPattern =
        abs(
            fract(
                (
                    position.x +
                    halfSize.x
                ) /
                2.0
            ) -
            0.5
        );

    float horizontalTicks =
        1.0 -
        smoothstep(
            0.42,
            0.49,
            horizontalPattern
        );

    float nearTopBottom =
        1.0 -
        smoothstep(
            0.0,
            0.12,
            abs(
                abs(position.y) -
                halfSize.y
            )
        );

    horizontalTicks *=
        nearTopBottom;

    float verticalPattern =
        abs(
            fract(
                (
                    position.y +
                    halfSize.y
                ) /
                1.5
            ) -
            0.5
        );

    float verticalTicks =
        1.0 -
        smoothstep(
            0.42,
            0.49,
            verticalPattern
        );

    float nearLeftRight =
        1.0 -
        smoothstep(
            0.0,
            0.12,
            abs(
                abs(position.x) -
                halfSize.x
            )
        );

    verticalTicks *=
        nearLeftRight;

    return max(
        horizontalTicks,
        verticalTicks
    );
}

// ============================================================
// 主函数
// ============================================================

void main()
{
    vec2 fragCoord = shadertoyFragCoord();
    float animTime = iTime * playAmt();

    int year;
    int month;
    int day;
    int hour;
    int minute;
    int second;

    getCurrentDateTime(
        year,
        month,
        day,
        hour,
        minute,
        second
    );

    // ========================================================
    // 移动端自适应
    // ========================================================

    float marginCells =
        5.0;

    float cellScale =
        min(
            iResolution.x /
            (
                float(GRID_W) +
                marginCells * 2.0
            ),

            iResolution.y /
            (
                float(GRID_H) +
                marginCells * 2.0
            )
        );

    vec2 centeredPosition =
        (
            fragCoord -
            0.5 * iResolution.xy
        ) /
        cellScale;

    vec2 gridPosition =
        centeredPosition +
        vec2(
            float(GRID_W),
            float(GRID_H)
        ) * 0.5;

    ivec2 cell =
        ivec2(
            floor(gridPosition)
        );

    vec2 localPosition =
        fract(gridPosition) -
        0.5;

    vec2 uv =
        fragCoord /
        iResolution.xy;

    vec2 centeredUV =
        uv -
        0.5;

    centeredUV.x *=
        iResolution.x /
        iResolution.y;

    // ========================================================
    // 背景
    // ========================================================

    vec3 color =
        vec3(
            0.004,
            0.010,
            0.022
        );

    float radialDistance =
        length(
            centeredUV
        );

    color +=
        vec3(
            0.010,
            0.045,
            0.085
        ) *
        (
            1.0 -
            smoothstep(
                0.0,
                0.95,
                radialDistance
            )
        );

    color +=
        vec3(
            0.035,
            0.000,
            0.065
        ) *
        (
            1.0 -
            smoothstep(
                0.10,
                1.10,
                radialDistance
            )
        );

    // ========================================================
    // 雷达式环形波纹
    // ========================================================

    color +=
        renderRadar(
            centeredPosition,
            animTime
        );

    // ========================================================
    // 背景细网格
    // ========================================================

    vec2 backgroundGrid =
        fract(
            uv *
            vec2(
                iResolution.x / 28.0,
                iResolution.y / 28.0
            )
        );

    float gridDistance =
        min(
            min(
                backgroundGrid.x,
                1.0 -
                backgroundGrid.x
            ),

            min(
                backgroundGrid.y,
                1.0 -
                backgroundGrid.y
            )
        );

    float gridLine =
        1.0 -
        smoothstep(
            0.0,
            0.045,
            gridDistance
        );

    color +=
        vec3(
            0.02,
            0.08,
            0.12
        ) *
        gridLine *
        0.035;

    // ========================================================
    // HUD 外框
    // ========================================================

    vec2 frameHalfSize =
        vec2(
            float(GRID_W) * 0.5 + 2.1,
            float(GRID_H) * 0.5 + 2.0
        );

    float outerFrame =
        renderHudFrame(
            centeredPosition,
            frameHalfSize,
            0.055
        );

    float outerFrameGlow =
        renderHudFrame(
            centeredPosition,
            frameHalfSize,
            0.14
        );

    vec2 innerHalfSize =
        frameHalfSize -
        vec2(
            0.55,
            0.55
        );

    float innerFrame =
        renderHudFrame(
            centeredPosition,
            innerHalfSize,
            0.022
        );

    float framePulse =
        0.80 +
        0.20 *
        sin(
            animTime * 1.4
        );

    color +=
        vec3(
            0.03,
            0.78,
            1.00
        ) *
        outerFrame *
        0.70 *
        framePulse;

    color +=
        vec3(
            0.01,
            0.45,
            0.75
        ) *
        outerFrameGlow *
        0.12;

    color +=
        vec3(
            0.62,
            0.20,
            1.00
        ) *
        innerFrame *
        0.22;

    // HUD 刻度
    float hudTicks =
        renderHudTicks(
            centeredPosition,
            frameHalfSize
        );

    color +=
        vec3(
            0.10,
            0.65,
            0.90
        ) *
        hudTicks *
        0.20;

    // ========================================================
    // 横向扫描光带
    // ========================================================

    float scanProgress =
        fract(
            animTime * 0.085
        );

    float scanY =
        mix(
            -frameHalfSize.y,
            frameHalfSize.y,
            scanProgress
        );

    float scanDistance =
        abs(
            centeredPosition.y -
            scanY
        );

    float scanWidthMask =
        1.0 -
        smoothstep(
            frameHalfSize.x - 1.5,
            frameHalfSize.x,
            abs(centeredPosition.x)
        );

    float scanCore =
        exp(
            -scanDistance * 22.0
        ) *
        scanWidthMask;

    float scanGlow =
        exp(
            -scanDistance * 2.2
        ) *
        scanWidthMask;

    color +=
        vec3(
            0.18,
            0.95,
            1.00
        ) *
        scanCore *
        0.42;

    color +=
        vec3(
            0.02,
            0.48,
            0.80
        ) *
        scanGlow *
        0.10;

    // ========================================================
    // 顶部日进度条
    // ========================================================

    float dayProgress =
        mod(
            iDate.w,
            86400.0
        ) /
        86400.0;

    vec2 topBarStart =
        vec2(
            -frameHalfSize.x + 3.0,
            frameHalfSize.y + 0.42
        );

    vec2 topBarEnd =
        vec2(
            frameHalfSize.x - 3.0,
            frameHalfSize.y + 0.42
        );

    float topTrack =
        lineAA(
            centeredPosition,
            topBarStart,
            topBarEnd,
            0.020
        );

    float topFill =
        lineAA(
            centeredPosition,
            topBarStart,
            mix(
                topBarStart,
                topBarEnd,
                dayProgress
            ),
            0.055
        );

    color +=
        vec3(
            0.04,
            0.22,
            0.35
        ) *
        topTrack *
        0.45;

    color +=
        vec3(
            0.02,
            0.86,
            1.00
        ) *
        topFill *
        0.80;

    // ========================================================
    // 底部秒进度条
    // ========================================================

    float secondProgress =
        fract(
            iDate.w
        );

    vec2 bottomBarStart =
        vec2(
            -frameHalfSize.x + 3.0,
            -frameHalfSize.y - 0.42
        );

    vec2 bottomBarEnd =
        vec2(
            frameHalfSize.x - 3.0,
            -frameHalfSize.y - 0.42
        );

    float bottomTrack =
        lineAA(
            centeredPosition,
            bottomBarStart,
            bottomBarEnd,
            0.020
        );

    float bottomFill =
        lineAA(
            centeredPosition,
            bottomBarStart,
            mix(
                bottomBarStart,
                bottomBarEnd,
                secondProgress
            ),
            0.055
        );

    color +=
        vec3(
            0.20,
            0.04,
            0.30
        ) *
        bottomTrack *
        0.45;

    color +=
        vec3(
            0.85,
            0.20,
            1.00
        ) *
        bottomFill *
        0.78;

    // ========================================================
    // 数值标签
    // ========================================================

    float labelScale =
        0.33;

    // 左上：小时
    float hourLabel =
        renderTinyNumber2(
            centeredPosition,
            vec2(
                -frameHalfSize.x + 0.75,
                frameHalfSize.y - 2.35
            ),
            labelScale,
            hour
        );

    // 右上：分钟
    float minuteLabel =
        renderTinyNumber2(
            centeredPosition,
            vec2(
                frameHalfSize.x - 3.05,
                frameHalfSize.y - 2.35
            ),
            labelScale,
            minute
        );

    // 左下：月份
    float monthLabel =
        renderTinyNumber2(
            centeredPosition,
            vec2(
                -frameHalfSize.x + 0.75,
                -frameHalfSize.y + 0.75
            ),
            labelScale,
            month
        );

    // 右下：秒钟
    float secondLabel =
        renderTinyNumber2(
            centeredPosition,
            vec2(
                frameHalfSize.x - 3.05,
                -frameHalfSize.y + 0.75
            ),
            labelScale,
            second
        );

    color +=
        vec3(
            0.05,
            0.88,
            1.00
        ) *
        (
            hourLabel +
            minuteLabel
        ) *
        0.85;

    color +=
        vec3(
            0.82,
            0.24,
            1.00
        ) *
        (
            monthLabel +
            secondLabel
        ) *
        0.82;

    // ========================================================
    // 中心瞄准标记
    // ========================================================

    float centerCross =
        lineAA(
            centeredPosition,
            vec2(-1.0, 0.0),
            vec2(-0.25, 0.0),
            0.025
        ) +
        lineAA(
            centeredPosition,
            vec2(0.25, 0.0),
            vec2(1.0, 0.0),
            0.025
        ) +
        lineAA(
            centeredPosition,
            vec2(0.0, -1.0),
            vec2(0.0, -0.25),
            0.025
        ) +
        lineAA(
            centeredPosition,
            vec2(0.0, 0.25),
            vec2(0.0, 1.0),
            0.025
        );

    float centerRing =
        ringAA(
            centeredPosition,
            0.20,
            0.018
        );

    color +=
        vec3(
            0.06,
            0.75,
            1.00
        ) *
        centerCross *
        0.11;

    color +=
        vec3(
            0.80,
            0.25,
            1.00
        ) *
        centerRing *
        0.16;

    // ========================================================
    // 时间反应堆矩阵
    // ========================================================

    bool insideGrid =
        cell.x >= 0 &&
        cell.x < GRID_W &&
        cell.y >= 0 &&
        cell.y < GRID_H;

    if (insideGrid)
    {
        float glyphOn =
            sampleLayoutGlyph(
                cell,
                year,
                month,
                day,
                hour,
                minute,
                second
            );

        float lineType =
            step(
                float(DATE_Y),
                float(cell.y)
            );

        vec3 moduleColor =
            renderReactorModule(
                localPosition,
                cell,
                glyphOn,
                lineType,
                animTime
            );

        // 扫描线经过时，模块局部增强
        float moduleScanBoost =
            exp(
                -scanDistance * 3.8
            );

        moduleColor *=
            1.0 +
            moduleScanBoost *
            0.38;

        color +=
            moduleColor;
    }

    // ========================================================
    // 全局扫描纹理
    // ========================================================

    float fineScan =
        0.5 +
        0.5 *
        sin(
            fragCoord.y * 1.4 +
            animTime * 2.5
        );

    color *=
        0.987 +
        fineScan *
        0.013;

    // ========================================================
    // 暗角
    // ========================================================

    float vignetteBase =
        16.0 *
        uv.x *
        uv.y *
        (1.0 - uv.x) *
        (1.0 - uv.y);

    float vignette =
        0.36 +
        0.64 *
        pow(
            max(
                vignetteBase,
                0.0
            ),
            0.17
        );

    color *=
        vignette;

    // ========================================================
    // 色调映射
    // ========================================================

    color =
        1.0 -
        exp(
            -color * 1.18
        );

    color = clamp(color, 0.0, 1.0);
    float lum = max(color.r, max(color.g, color.b));
    float a = smoothstep(0.02, 0.10, lum) * (0.72 + 0.12 * energyAmt());
    outputLayer(color, clamp(a, 0.0, 1.0));
}
