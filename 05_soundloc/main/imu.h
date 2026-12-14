/* BMI270 采样（I2C + data-ready 中断） */
#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    float   acc[3];     /* g，设备坐标 */
    float   gyr[3];     /* rad/s，设备坐标 */
    int64_t t_us;       /* esp_timer 时间戳 */
} imu_sample_t;

typedef void (*imu_cb_t)(const imu_sample_t *s);

/* 初始化 I2C + BMI270，并启动按 data-ready 触发的采样任务 */
esp_err_t imu_init(imu_cb_t cb);

/* 取最近一次样本（调试用） */
bool imu_latest(imu_sample_t *out);

#ifdef __cplusplus
}
#endif
