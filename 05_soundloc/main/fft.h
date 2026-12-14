/* 极简 radix-2 复数 FFT */
#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* 初始化旋转因子表，n 必须是 2 的幂。重复调用同一 n 无副作用。 */
void fft_init(int n);

/* 就地变换，n 由 fft_init 决定。inverse=true 时做逆变换并除以 n。 */
void fft_run(float *re, float *im, bool inverse);

#ifdef __cplusplus
}
#endif
