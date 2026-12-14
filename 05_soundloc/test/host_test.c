/*
 * PC 上验证 doa.c / fft.c 的算法正确性（不需要硬件）
 *
 * 做法：在频域给 4 个虚拟麦克风的信号加上精确的分数延迟（远场平面波），
 * 加上可调信噪比的独立白噪声，喂给 doa_process()，对比估计方向与真值。
 *
 * 编译（MinGW/gcc）：
 *   gcc -O2 -std=gnu11 -I main -I test/stub -o test/doa_test.exe ^
 *       main/doa.c main/fft.c test/host_test.c -lm
 * 运行：
 *   test\doa_test.exe
 */

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app_config.h"
#include "doa.h"
#include "fft.h"

#define N   MIC_WINDOW_FRAMES
#define FS  ((float)MIC_SAMPLE_RATE)
#define RAD2DEG 57.295779513082f

static const float k_pos_mm[MIC_NUM][3] = MIC_POS_MM_INIT;
static const int s_pair[DOA_PAIR_NUM][2] = {{0, 1}, {0, 2}, {0, 3}, {1, 2}, {1, 3}, {2, 3}};
static float s_pos[MIC_NUM][3];

static unsigned s_seed = 12345u;
static float frand(void)
{
    s_seed = s_seed * 1103515245u + 12345u;
    return ((float)((s_seed >> 8) & 0xFFFF) / 32768.0f) - 1.0f;
}

static void dir_from_az_el(float az_deg, float el_deg, float p[3])
{
    const float az = az_deg / RAD2DEG;
    const float el = el_deg / RAD2DEG;
    p[0] = cosf(el) * sinf(az);
    p[1] = cosf(el) * cosf(az);
    p[2] = sinf(el);
}

static float ang_err_deg(const float a[3], const float b[3])
{
    float d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    if (d > 1.0f) {
        d = 1.0f;
    }
    if (d < -1.0f) {
        d = -1.0f;
    }
    return acosf(d) * RAD2DEG;
}

/* 生成理想平面波：x_i(t) = s(t + (p·r_i)/c)，p 由阵列指向声源。
 * 用 Lanczos 加窗 sinc 分数延迟滤波器，物理含义无歧义。 */
#define FLT_K  16
#define SRC_LEN (N + 4 * FLT_K)
static float s_src[SRC_LEN];

static float sincf(float x)
{
    if (fabsf(x) < 1e-9f) {
        return 1.0f;
    }
    const float px = (float)M_PI * x;
    return sinf(px) / px;
}

static void make_wave(const float p[3], float snr, int32_t out[MIC_NUM][N])
{
    for (int i = 0; i < SRC_LEN; i++) {
        s_src[i] = frand();
    }

    for (int c = 0; c < MIC_NUM; c++) {
        /* 相对阵列原点的传播时延，折算成采样数；声源一侧的麦克风提前收到 */
        /* 声源一侧的麦克风提前收到，所以取负号（和 host_2mic.c 一致） */
        const float d = -(p[0] * s_pos[c][0] + p[1] * s_pos[c][1] + p[2] * s_pos[c][2])
                        / SOUND_SPEED_MPS * FS;
        const int I = (int)floorf(d);
        const float f = d - (float)I;

        float acc2 = 0.0f;
        static float buf[N];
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
        const float noise = sig / powf(10.0f, snr / 20.0f);
        for (int i = 0; i < N; i++) {
            float v = buf[i] / sig + noise * frand();
            v *= 1000000.0f;                    /* 约 -18 dBFS */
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

/* 参考实现：时域直接互相关峰值（抛物线插值），单位 µs。
 * 定义与固件一致：x_a(t) ≈ x_b(t - tau) 时 tau > 0。 */
static float ref_tdoa_us(const int32_t a[N], const int32_t b[N])
{
    const int L = 8;
    float c[2 * L + 1];
    float best = -1e30f;
    int bi = 0;
    for (int l = -L; l <= L; l++) {
        double acc = 0.0;
        for (int n = L; n < N - L; n++) {
            acc += (double)a[n] * (double)b[n + l];
        }
        c[l + L] = (float)(acc / (double)N);
        if (c[l + L] > best) {
            best = c[l + L];
            bi = l;
        }
    }
    float delta = 0.0f;
    if (bi > -L && bi < L) {
        const float y0 = c[bi - 1 + L], y1 = c[bi + L], y2 = c[bi + 1 + L];
        const float den = y0 - 2.0f * y1 + y2;
        if (fabsf(den) > 1e-12f) {
            delta = 0.5f * (y0 - y2) / den;
        }
    }
    return ((float)bi + delta) / FS * 1e6f;
}

static void print_pairs(const doa_result_t *r, int32_t sig[MIC_NUM][N], const float p[3])
{
    printf("     tdoa_us:");
    for (int q = 0; q < DOA_PAIR_NUM; q++) {
        printf(" %+7.1f", (double)r->tdoa_us[q]);
    }
    printf("\n   参考tdoa:");
    for (int q = 0; q < DOA_PAIR_NUM; q++) {
        printf(" %+7.1f", (double)ref_tdoa_us(sig[s_pair[q][0]], sig[s_pair[q][1]]));
    }
    printf("\n   理论tdoa:");
    for (int q = 0; q < DOA_PAIR_NUM; q++) {
        const int a = s_pair[q][0], b = s_pair[q][1];
        float tau = 0.0f;
        for (int k = 0; k < 3; k++) {
            /* τ_ab = t_b - t_a = u·(r_a - r_b)/c */
            tau += p[k] * (s_pos[a][k] - s_pos[b][k]);
        }
        printf(" %+7.1f", (double)(tau / SOUND_SPEED_MPS * 1e6f));
    }
    printf("\n     pairconf:");
    for (int q = 0; q < DOA_PAIR_NUM; q++) {
        printf(" %7.2f", (double)r->pair_conf[q]);
    }
    printf("   rms_db: %.1f %.1f %.1f %.1f  mask=0x%02x\n",
           (double)r->rms_db[0], (double)r->rms_db[1], (double)r->rms_db[2],
           (double)r->rms_db[3], r->pair_mask);
}

int main(void)
{
    doa_init();                 /* 固件里也是先 doa_init 再跑（内部会 fft_init） */

    for (int c = 0; c < MIC_NUM; c++) {
        for (int k = 0; k < 3; k++) {
            s_pos[c][k] = k_pos_mm[c][k] * 0.001f;
        }
    }

    /* FFT 往返自检 */
    {
        static float a[N], b[N], bi[N];
        for (int i = 0; i < N; i++) {
            a[i] = frand();
            b[i] = a[i];
            bi[i] = 0.0f;
        }
        fft_run(b, bi, false);
        fft_run(b, bi, true);
        float e = 0.0f;
        for (int i = 0; i < N; i++) {
            e += fabsf(b[i] - a[i]);
        }
        printf("FFT 往返误差: %.3e\n", (double)(e / (float)N));
    }

    /* (方位, 俯仰) 扫描，不同信噪比 */
    const float snrs[] = {40.0f, 20.0f, 10.0f, 0.0f, -10.0f, -20.0f};
    const int nsnr = (int)(sizeof(snrs) / sizeof(snrs[0]));

    printf("\n%-6s %-9s %-9s %-9s %-9s %-8s\n",
           "SNR", "有效帧", "中位误差", "90%误差", "最大误差", "平均conf");
    for (int s = 0; s < nsnr; s++) {
        static float errs_all[2160];
        int ne = 0, nvalid = 0, ntot = 0;
        float conf_sum = 0.0f;

        for (int az = 0; az < 360; az += 10) {
            for (int el = -60; el <= 60; el += 30) {
                for (int trial = 0; trial < 2; trial++) {
                    float p[3];
                    dir_from_az_el((float)az, (float)el, p);

                    static int32_t sig[MIC_NUM][N];
                    make_wave(p, snrs[s], sig);

                    const int32_t *ch[MIC_NUM] = {sig[0], sig[1], sig[2], sig[3]};
                    doa_result_t r;
                    doa_process(ch, &r);
                    ntot++;
                    if (r.valid && r.conf > 0.45f) {
                        if (ne < 2160) {
                            errs_all[ne++] = ang_err_deg(r.dir, p);
                        }
                        nvalid++;
                        conf_sum += r.conf;
                    }
                }
            }
        }

        for (int i = 0; i < ne; i++) {
            for (int j = i + 1; j < ne; j++) {
                if (errs_all[j] < errs_all[i]) {
                    const float t = errs_all[i];
                    errs_all[i] = errs_all[j];
                    errs_all[j] = t;
                }
            }
        }
        const float med = (ne > 0) ? errs_all[ne / 2] : -1.0f;
        const float p90 = (ne > 0) ? errs_all[(ne * 9) / 10] : -1.0f;
        const float mx = (ne > 0) ? errs_all[ne - 1] : -1.0f;
        printf("%-6.0f %3d/%-5d %-9.2f %-9.2f %-9.2f %.2f\n",
               (double)snrs[s], nvalid, ntot, (double)med, (double)p90, (double)mx,
               (double)(nvalid ? conf_sum / (float)nvalid : 0.0f));
    }

    /* 详细打印几个方向 */
    printf("\n--- 单方向明细 (SNR 20 dB) ---\n");
    const int az_list[] = {0, 45, 90, 135, 180, 225, 270, 315};
    for (int i = 0; i < 8; i++) {
        for (int el = -30; el <= 30; el += 30) {
            float p[3];
            dir_from_az_el((float)az_list[i], (float)el, p);
            static int32_t sig[MIC_NUM][N];
            make_wave(p, 20.0f, sig);
            const int32_t *ch[MIC_NUM] = {sig[0], sig[1], sig[2], sig[3]};
            doa_result_t r;
            doa_process(ch, &r);
            printf("真值 az=%4d el=%+4d -> 估计 az=%+7.1f el=%+6.1f  err=%5.2f°  conf=%.2f res=%.1fmm\n",
                   az_list[i], el, (double)r.az_deg, (double)r.el_deg,
                   (double)ang_err_deg(r.dir, p), (double)r.conf, (double)r.resid_mm);
            print_pairs(&r, sig, p);
        }
    }
    return 0;
}
