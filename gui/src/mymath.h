/* 裸机环境下没有 libm。单精度指令能内联的用 gcc 内建函数（编译参数带 -fno-math-errno，
 * sqrt 才会直接生成 fsqrt 指令而不是调库），不能内联的（exp/log/pow/cos/acos）在 mymath.c 里自己实现。
 * 精度按单误差设计，够画图和光栅化字形用。 */
#ifndef MYMATH_H
#define MYMATH_H

static inline float m_fabsf(float x) { return __builtin_fabsf(x); }
static inline float m_sqrtf(float x) { return __builtin_sqrtf(x); }
static inline float m_floorf(float x) { return __builtin_floorf(x); }
static inline float m_ceilf(float x) { return __builtin_ceilf(x); }
static inline float m_truncf(float x) { return __builtin_truncf(x); }
static inline float m_fmodf(float x, float y) { return x - m_truncf(x / y) * y; }

float m_expf(float x);
float m_logf(float x);
float m_powf(float x, float y);
float m_cosf(float x);
float m_acosf(float x);

#endif
