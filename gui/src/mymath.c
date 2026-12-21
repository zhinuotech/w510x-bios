/* 单精度初等函数，裸机环境下替代 libm。区间约缩后用泰勒级数，误差都在 1e-6 以下。 */
#include "w510.h"
#include "mymath.h"

static const float LN2 = 0.6931471805599453f;

static float ldexpf_(float x, int e)          /* x * 2^e，对规格化数直接改阶码 */
{
    u32 bits;
    memcpy(&bits, &x, 4);
    if ((bits & 0x7F800000u) == 0) return x;
    int n = (int)(bits >> 23) + e;
    if (n >= 0xFF) { bits = 0x7F800000u; }            /* 溢出：+inf（输入 x 只会是正数） */
    else if (n <= 0) return 0.0f;
    else bits = (bits & 0x807FFFFFu) | ((u32)n << 23);
    memcpy(&x, &bits, 4);
    return x;
}

float m_expf(float x)
{
    if (x > 88.0f) x = 88.0f;
    if (x < -88.0f) return 0.0f;
    float n = m_floorf(x / LN2 + 0.5f);
    float r = x - n * LN2;                            /* |r| <= 0.347 */
    float p = 1.0f / 5040.0f, s;
    s = 1.0f + r * (1.0f + r * (1.0f / 2 + r * (1.0f / 6 + r * (1.0f / 24 + r * (1.0f / 120 + r * (1.0f / 720 + r * p))))));
    return ldexpf_(s, (int)n);
}

float m_logf(float x)
{
    if (x <= 0.0f) return -1e30f;
    u32 bits;
    memcpy(&bits, &x, 4);
    int e = (int)(bits >> 23) - 127;
    bits = (bits & 0x007FFFFFu) | 0x3F800000u;        /* 尾数 m 在 [1,2) */
    float m;
    memcpy(&m, &bits, 4);
    if (m > 1.41421356f) { m *= 0.5f; e++; }          /* 收到 [0.707,1.414)，u 不超过 0.172 */
    float u = (m - 1.0f) / (m + 1.0f), u2 = u * u;
    float s = 1.0f / 13;
    s = 1.0f / 11 + u2 * s; s = 1.0f / 9 + u2 * s; s = 1.0f / 7 + u2 * s;
    s = 1.0f / 5 + u2 * s; s = 1.0f / 3 + u2 * s;
    return 2.0f * u * (1.0f + u2 * s) + (float)e * LN2;
}

float m_powf(float x, float y)
{
    if (x < 0.0f) return -1e30f;
    if (x == 0.0f) return y > 0.0f ? 0.0f : 1e30f;
    if (y == 0.0f) return 1.0f;
    return m_expf(y * m_logf(x));
}

static float sinf_(float r)                            /* |r| <= pi/4 */
{
    float r2 = r * r;
    return r * (1.0f + r2 * (-1.0f / 6 + r2 * (1.0f / 120 + r2 * (-1.0f / 5040 + r2 * (1.0f / 362880)))));
}

static float cosf_(float r)
{
    float r2 = r * r;
    return 1.0f + r2 * (-1.0f / 2 + r2 * (1.0f / 24 + r2 * (-1.0f / 720 + r2 * (1.0f / 40320))));
}

float m_cosf(float x)
{
    const float PIO2_HI = 1.5707962512969971f, PIO2_LO = 7.5497894158615964e-8f;
    float k = m_floorf(x / PIO2_HI + 0.5f);
    float r = (x - k * PIO2_HI) - k * PIO2_LO;
    switch (((int)k) & 3) {
    case 0: return cosf_(r);
    case 1: return -sinf_(r);
    case 2: return -cosf_(r);
    default: return sinf_(r);
    }
}

float m_acosf(float x)
{
    const float PI = 3.14159265358979324f;
    if (x >= 1.0f) return 0.0f;
    if (x <= -1.0f) return PI;
    if (x == 0.0f) return PI * 0.5f;
    int neg = x < 0.0f;
    if (neg) x = -x;
    float a;                                          /* acos(x) = atan(sqrt(1-x^2)/x) */
    if (x < 0.5f) {
        float z = m_sqrtf((1.0f - x) * (1.0f + x)) / x;   /* z >= 1.73 */
        float inv = 1.0f / z;
        float t = (inv - 0.57735027f) / (1.0f + inv * 0.57735027f);   /* atan(inv) = pi/6 + atan(t) */
        float t2 = t * t;
        float s = 1.0f / 13;
        s = 1.0f / 11 + t2 * s; s = 1.0f / 9 + t2 * s; s = 1.0f / 7 + t2 * s;
        s = 1.0f / 5 + t2 * s; s = 1.0f / 3 + t2 * s;
        a = PI * 0.5f - (PI / 6.0f + t * (1.0f + t2 * s));
    } else {
        float z = m_sqrtf((1.0f - x) * (1.0f + x)) / x;   /* z <= 1.73 */
        if (z > 0.26794919f) {
            float t = (z - 0.57735027f) / (1.0f + z * 0.57735027f);
            float t2 = t * t;
            float s = 1.0f / 13;
            s = 1.0f / 11 + t2 * s; s = 1.0f / 9 + t2 * s; s = 1.0f / 7 + t2 * s;
            s = 1.0f / 5 + t2 * s; s = 1.0f / 3 + t2 * s;
            a = PI / 6.0f + t * (1.0f + t2 * s);
        } else {
            float t = z, t2 = t * t;
            float s = 1.0f / 13;
            s = 1.0f / 11 + t2 * s; s = 1.0f / 9 + t2 * s; s = 1.0f / 7 + t2 * s;
            s = 1.0f / 5 + t2 * s; s = 1.0f / 3 + t2 * s;
            a = t * (1.0f + t2 * s);
        }
    }
    return neg ? PI - a : a;
}
