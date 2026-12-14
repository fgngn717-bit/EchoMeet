#include "fft.h"

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "esp_log.h"

#define TWO_PI_F 6.283185307179586f

static const char *TAG = "fft";

static int s_n = 0;             /* 变换长度 */
static int s_bits = 0;          /* log2(n) */
static float *s_cos = NULL;     /* 前向旋转因子 cos(2*pi*k/n)   k = 0..n/2-1 */
static float *s_sin = NULL;     /* 前向旋转因子 -sin(2*pi*k/n) */
static uint16_t *s_rev = NULL;  /* 位反转索引表 */

void fft_init(int n)
{
    if (n < 4 || (n & (n - 1)) != 0) {
        ESP_LOGE(TAG, "长度必须是 >=4 的 2 的幂: %d", n);
        abort();
    }
    if (n == s_n) {
        return;
    }

    free(s_cos);
    free(s_sin);
    free(s_rev);
    s_cos = NULL;
    s_sin = NULL;
    s_rev = NULL;

    s_cos = (float *)malloc(sizeof(float) * (size_t)(n / 2));
    s_sin = (float *)malloc(sizeof(float) * (size_t)(n / 2));
    s_rev = (uint16_t *)malloc(sizeof(uint16_t) * (size_t)n);
    if (!s_cos || !s_sin || !s_rev) {
        ESP_LOGE(TAG, "内存不足");
        abort();
    }

    s_n = n;
    s_bits = 0;
    while ((1 << s_bits) < n) {
        s_bits++;
    }

    /* 旋转因子表：W_k = exp(-j*2*pi*k/n)，复数 (cos, sin) 存成 (s_cos, s_sin)
     * 其中 s_sin 已经带上负号，所以蝶形里直接用即可。 */
    for (int k = 0; k < n / 2; k++) {
        double ang = -2.0 * 3.14159265358979323846 * (double)k / (double)n;
        s_cos[k] = (float)cos(ang);
        s_sin[k] = (float)sin(ang);
    }

    for (int i = 0; i < n; i++) {
        unsigned r = 0;
        unsigned v = (unsigned)i;
        for (int b = 0; b < s_bits; b++) {
            r = (r << 1) | (v & 1u);
            v >>= 1;
        }
        s_rev[i] = (uint16_t)r;
    }

    ESP_LOGI(TAG, "初始化完成 n=%d", n);
}

void fft_run(float *re, float *im, bool inverse)
{
    const int n = s_n;
    if (n == 0) {
        return;
    }

    /* 1. 位反转重排 */
    for (int i = 0; i < n; i++) {
        int j = s_rev[i];
        if (j > i) {
            float tr = re[i];
            re[i] = re[j];
            re[j] = tr;
            float ti = im[i];
            im[i] = im[j];
            im[j] = ti;
        }
    }

    /* 2. 蝶形运算 */
    const float sign = inverse ? -1.0f : 1.0f;   /* 逆变换相当于旋转因子取共轭 */
    for (int len = 2; len <= n; len <<= 1) {
        const int half = len >> 1;
        const int step = n / len;
        for (int base = 0; base < n; base += len) {
            int tk = 0;
            for (int j = 0; j < half; j++) {
                const float wr = s_cos[tk];
                const float wi = s_sin[tk] * sign;
                tk += step;

                const int a = base + j;
                const int b = a + half;
                const float xr = re[b] * wr - im[b] * wi;
                const float xi = re[b] * wi + im[b] * wr;

                re[b] = re[a] - xr;
                im[b] = im[a] - xi;
                re[a] += xr;
                im[a] += xi;
            }
        }
    }

    /* 3. 逆变换归一化 */
    if (inverse) {
        const float scale = 1.0f / (float)n;
        for (int i = 0; i < n; i++) {
            re[i] *= scale;
            im[i] *= scale;
        }
    }
}
