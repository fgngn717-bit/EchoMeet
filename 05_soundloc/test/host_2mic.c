/*
 * PC 上验证 2 麦模式（MIC_NUM = 2）的方向解算符号和精度，不需要硬件。
 *
 * 原理：造一个远场平面波，按几何给两颗麦加精确的分数延迟，
 *       喂给 doa_process()，看估计的 az 与真值是否一致（重点是符号）。
 *
 * 编译（MinGW/gcc），在 05_soundloc 目录下：
 *   gcc -O2 -std=gnu11 -I main -I test/stub -o test/doa_2mic.exe ^
 *       main/doa.c main/fft.c test/host_2mic.c -lm
 * 运行：
 *   test\doa_2mic.exe
 */

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "app_config.h"
#include "doa.h"
#include "fft.h"

#define N   MIC_WINDOW_FRAMES
#define FS  ((float)MIC_SAMPLE_RATE)
#define R2D 57.295779513082f

static const float k_pos_mm[MIC_NUM][3] = MIC_POS_MM_INIT;
static float s_pos[MIC_NUM][3];

static unsigned s_seed = 20251214u;
static float frand(void)
{
    s_seed = s_seed * 1103515245u + 12345u;
    return ((float)((s_seed >> 8) & 0xFFFF) / 32768.0f) - 1.0f;
}

static float sincf(float x)
{
    if (fabsf(x) < 1e-9f) {
        return 1.0f;
    }
    const float px = (float)M_PI * x;
    return sinf(px) / px;
}

#define FLT_K  16
#define SRC_LEN (N + 4 * FLT_K)
static float s_src[SRC_LEN];

/* 声源方向：水平角 az、俯仰 0，单位向量 p（阵列 -> 声源） */
static void dir_from_az(float az_deg, float p[3])
{
    const float az = az_deg / R2D;
    p[0] = sinf(az);
    p[1] = cosf(az);
    p[2] = 0.0f;
}

static void make_wave(float az_deg, float snr_db, int32_t out[MIC_NUM][N])
{
    float p[3];
    dir_from_az(az_deg, p);

    for (int i = 0; i < SRC_LEN; i++) {
        s_src[i] = frand();
    }

    static float buf[N];
    for (int c = 0; c < MIC_NUM; c++) {
        /* 传播时延（采样）：声源一侧的麦提前收到，所以取负号 */
        const float d = -(p[0] * s_pos[c][0] + p[1] * s_pos[c][1] + p[2] * s_pos[c][2])
                        / SOUND_SPEED_MPS * FS;
        const int I = (int)floorf(d);
        const float f = d - (float)I;

        float acc2 = 0.0f;
        for (int n = 0; n < N; n++) {
            float acc = 0.0f;
            for (int k = -FLT_K; k <= FLT_K; k++) {
                const float x = (float)k - f;
                const float h = sincf(x) * sincf(x / (float)FLT_K);
                const int idx = n + 2 * FLT_K - I - k;
                if (idx >= 0 && idx < SRC_LEN) {
                    acc += s_src[idx] * h;
                }
            }
            buf[n] = acc;
            acc2 += acc * acc;
        }

        const float sig = sqrtf(acc2 / (float)N) + 1e-12f;
        const float noise = sig / powf(10.0f, snr_db / 20.0f);
        for (int i = 0; i < N; i++) {
            float v = buf[i] / sig + noise * frand();
            v *= 1000000.0f;                 /* 约 -18 dBFS */
            if (v > 8388607.0f) {
                v = 8388607.0f;
            }
            if (v < -8388608.0f) {
                v = -8388608.0f;
            }
            out[c][i] = (int32_t)v;
        }
    }
}

/* 2 麦单次估计：返回 az（前半球约定，-90..+90） */
static float run_once(float az_true, float snr_db, doa_result_t *r)
{
    static int32_t sig[MIC_NUM][N];
    make_wave(az_true, snr_db, sig);
    const int32_t *ch[MIC_NUM];
    for (int c = 0; c < MIC_NUM; c++) {
        ch[c] = sig[c];
    }
    doa_process(ch, r);
    return r->az_deg;
}

int main(void)
{
    doa_init();
    for (int c = 0; c < MIC_NUM; c++) {
        for (int k = 0; k < 3; k++) {
            s_pos[c][k] = k_pos_mm[c][k] * 0.001f;
        }
    }

    printf("== 2 麦模式 (MIC_NUM=%d, 间距 %.0f mm) ==\n\n", MIC_NUM,
           (double)(k_pos_mm[1][0] - k_pos_mm[0][0]));

    /* 1) 符号与精度：真值 az 从 -90 到 +90 */
    printf("%-9s %-9s %-9s %-7s %-7s\n", "真值az", "估计az", "误差", "conf", "tdoa_us");
    const float az_list[] = {-90, -75, -60, -45, -30, -15, 0, 15, 30, 45, 60, 75, 90};
    for (unsigned i = 0; i < sizeof(az_list) / sizeof(az_list[0]); i++) {
        doa_result_t r;
        float sum = 0.0f, csum = 0.0f;
        for (int t = 0; t < 5; t++) {
            sum += run_once(az_list[i], 20.0f, &r);
            csum += (r.valid ? r.conf : 0.0f);
        }
        const float est = sum / 5.0f;
        printf("%-9.0f %-9.1f %-9.1f %-7.2f %+8.1f\n",
               (double)az_list[i], (double)est, (double)(est - az_list[i]),
               (double)(csum / 5.0f), (double)r.tdoa_us[0]);
    }

    /* 2) 前后镜像：真值在后方，应解出它的镜像角 */
    printf("\n-- 前后镜像（2 麦本来就分不开）--\n");
    const float back[] = {105, 120, 135, 150, 165, 180};
    for (unsigned i = 0; i < sizeof(back) / sizeof(back[0]); i++) {
        doa_result_t r;
        run_once(back[i], 20.0f, &r);
        printf("真值 az=%5.0f -> 估计 az=%+6.1f  镜像=%+6.1f  (期望 %+.1f)\n",
               (double)back[i], (double)r.az_deg, (double)r.mirror_az_deg,
               (double)(180.0f - back[i]));
    }

    /* 3) 信噪比扫描 */
    printf("\n-- 信噪比 @ az=45 --\n");
    const float snrs[] = {40, 30, 20, 10, 0, -10, -20};
    for (unsigned i = 0; i < sizeof(snrs) / sizeof(snrs[0]); i++) {
        doa_result_t r;
        float sum = 0.0f, csum = 0.0f;
        int nv = 0;
        for (int t = 0; t < 10; t++) {
            sum += run_once(45.0f, snrs[i], &r);
            csum += r.conf;
            nv += r.valid ? 1 : 0;
        }
        printf("SNR %+5.0f dB -> az=%+6.1f  均值conf=%.2f  有效 %d/10\n",
               (double)snrs[i], (double)(sum / 10.0f), (double)(csum / 10.0f), nv);
    }
    return 0;
}
