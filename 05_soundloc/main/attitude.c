#include "attitude.h"

#include <math.h>
#include <string.h>

#include "esp_log.h"

static const char *TAG = "att";

#define DEG2RAD  0.017453292519943f
#define RAD2DEG  57.295779513082f

static float s_q[4] = {1.0f, 0.0f, 0.0f, 0.0f};    /* w, x, y, z，机体 -> 世界 */
static float s_gyro_bias[3];
static float s_err_i[3];

static const float KP = 0.8f;                       /* 比例增益 */
static const float KI = 0.05f;                      /* 积分增益（抑制陀螺零偏） */
static const float STILL_GYR = 0.03f;               /* rad/s，判静止门限 */
static const float STILL_ACC = 0.10f;               /* g，|acc|-1g 容差 */

static bool  s_still;
static int   s_still_cnt;

void attitude_init(void)
{
    s_q[0] = 1.0f;
    s_q[1] = 0.0f;
    s_q[2] = 0.0f;
    s_q[3] = 0.0f;
    memset(s_gyro_bias, 0, sizeof(s_gyro_bias));
    memset(s_err_i, 0, sizeof(s_err_i));
    s_still = false;
    s_still_cnt = 0;
    ESP_LOGI(TAG, "Mahony 滤波器就绪 (Kp=%.2f Ki=%.2f)", (double)KP, (double)KI);
}

static void quat_normalize(void)
{
    const float n = sqrtf(s_q[0] * s_q[0] + s_q[1] * s_q[1] + s_q[2] * s_q[2] + s_q[3] * s_q[3]);
    if (n < 1e-6f) {
        s_q[0] = 1.0f;
        s_q[1] = s_q[2] = s_q[3] = 0.0f;
        return;
    }
    for (int i = 0; i < 4; i++) {
        s_q[i] /= n;
    }
}

void attitude_update(const float acc[3], const float gyr[3], float dt)
{
    if (dt <= 0.0f || dt > 0.2f) {
        dt = 1.0f / 400.0f;
    }

    float ax = acc[0], ay = acc[1], az = acc[2];
    const float an = sqrtf(ax * ax + ay * ay + az * az);
    const float gnorm = sqrtf(gyr[0] * gyr[0] + gyr[1] * gyr[1] + gyr[2] * gyr[2]);

    /* 静止检测：角速度接近 0 且 |a| 接近 1g */
    const bool still_now = (gnorm < STILL_GYR) && (fabsf(an - 1.0f) < STILL_ACC);
    if (still_now) {
        if (s_still_cnt < 100000) {
            s_still_cnt++;
        }
    } else {
        s_still_cnt = 0;
    }
    s_still = (s_still_cnt > 250);              /* 约 0.6 s @400Hz */

    /* 静止时缓慢学习陀螺零偏 */
    if (s_still) {
        for (int i = 0; i < 3; i++) {
            s_gyro_bias[i] += 0.002f * (gyr[i] - s_gyro_bias[i]);
        }
    }

    float gx = gyr[0] - s_gyro_bias[0];
    float gy = gyr[1] - s_gyro_bias[1];
    float gz = gyr[2] - s_gyro_bias[2];

    if (an > 0.2f) {
        ax /= an;
        ay /= an;
        az /= an;

        /* 由四元数估计的重力方向（机体系） */
        const float vx = 2.0f * (s_q[1] * s_q[3] - s_q[0] * s_q[2]);
        const float vy = 2.0f * (s_q[0] * s_q[1] + s_q[2] * s_q[3]);
        const float vz = s_q[0] * s_q[0] - s_q[1] * s_q[1] - s_q[2] * s_q[2] + s_q[3] * s_q[3];

        /* 误差 = 实测重力 x 估计重力 */
        const float ex = ay * vz - az * vy;
        const float ey = az * vx - ax * vz;
        const float ez = ax * vy - ay * vx;

        s_err_i[0] += KI * ex * dt;
        s_err_i[1] += KI * ey * dt;
        s_err_i[2] += KI * ez * dt;
        /* 限幅，避免长期发散 */
        for (int i = 0; i < 3; i++) {
            if (s_err_i[i] > 0.3f) {
                s_err_i[i] = 0.3f;
            }
            if (s_err_i[i] < -0.3f) {
                s_err_i[i] = -0.3f;
            }
        }

        gx += KP * ex + s_err_i[0];
        gy += KP * ey + s_err_i[1];
        gz += KP * ez + s_err_i[2];
    }

    /* 一阶四元数积分 */
    const float qw = s_q[0], qx = s_q[1], qy = s_q[2], qz = s_q[3];
    const float h = 0.5f * dt;
    s_q[0] = qw + h * (-qx * gx - qy * gy - qz * gz);
    s_q[1] = qx + h * (qw * gx + qy * gz - qz * gy);
    s_q[2] = qy + h * (qw * gy - qx * gz + qz * gx);
    s_q[3] = qz + h * (qw * gz + qx * gy - qy * gx);
    quat_normalize();
}

void attitude_get_euler(float *roll_deg, float *pitch_deg, float *yaw_deg)
{
    const float w = s_q[0], x = s_q[1], y = s_q[2], z = s_q[3];

    const float roll = atan2f(2.0f * (w * x + y * z), 1.0f - 2.0f * (x * x + y * y));
    float sp = 2.0f * (w * y - z * x);
    if (sp > 1.0f) {
        sp = 1.0f;
    }
    if (sp < -1.0f) {
        sp = -1.0f;
    }
    const float pitch = asinf(sp);
    const float yaw = atan2f(2.0f * (w * z + x * y), 1.0f - 2.0f * (y * y + z * z));

    if (roll_deg) {
        *roll_deg = roll * RAD2DEG;
    }
    if (pitch_deg) {
        *pitch_deg = pitch * RAD2DEG;
    }
    if (yaw_deg) {
        *yaw_deg = yaw * RAD2DEG;
    }
}

void attitude_body_to_world(const float in[3], float out[3])
{
    const float w = s_q[0], x = s_q[1], y = s_q[2], z = s_q[3];
    const float R[3][3] = {
        {1.0f - 2.0f * (y * y + z * z), 2.0f * (x * y - w * z),       2.0f * (x * z + w * y)},
        {2.0f * (x * y + w * z),        1.0f - 2.0f * (x * x + z * z), 2.0f * (y * z - w * x)},
        {2.0f * (x * z - w * y),        2.0f * (y * z + w * x),        1.0f - 2.0f * (x * x + y * y)},
    };
    for (int r = 0; r < 3; r++) {
        out[r] = R[r][0] * in[0] + R[r][1] * in[1] + R[r][2] * in[2];
    }
}

void attitude_reset_yaw(void)
{
    /* 只保留倾斜（roll/pitch），把 yaw 归零：世界系绕 z 轴转到与当前机体系对齐 */
    float roll, pitch, yaw;
    attitude_get_euler(&roll, &pitch, &yaw);
    const float cy = cosf(-yaw * DEG2RAD * 0.5f);
    const float sy = sinf(-yaw * DEG2RAD * 0.5f);
    const float w = s_q[0], x = s_q[1], y = s_q[2], z = s_q[3];
    /* q_new = q_yaw_corr * q，q_yaw_corr = (cy, 0, 0, sy) */
    s_q[0] = cy * w - sy * z;
    s_q[1] = cy * x - sy * y;
    s_q[2] = cy * y + sy * x;
    s_q[3] = cy * z + sy * w;
    quat_normalize();
    memset(s_err_i, 0, sizeof(s_err_i));
    ESP_LOGI(TAG, "yaw 已清零");
}

bool attitude_stationary(void)
{
    return s_still;
}
