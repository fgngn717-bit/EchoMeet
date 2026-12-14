/* Mahony 互补滤波姿态解算（6 轴） */
#pragma once

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

void  attitude_init(void);

/* acc 单位 g，gyr 单位 rad/s（均为设备坐标），dt 单位 s */
void  attitude_update(const float acc[3], const float gyr[3], float dt);

/* 欧拉角，单位度。roll 绕 x(+右)，pitch 绕 y(+前)，yaw 绕 z(+上) */
void  attitude_get_euler(float *roll_deg, float *pitch_deg, float *yaw_deg);

/* 机体系 -> 世界系 旋转（世界系 z 轴指向地心，与加速度计重力方向一致） */
void  attitude_body_to_world(const float in[3], float out[3]);

/* 把当前朝向清零（世界系 x/y 平面对齐到当前机体系投影） */
void  attitude_reset_yaw(void);

/* 是否处于静止状态（用于判断 yaw 可信度） */
bool  attitude_stationary(void);

#ifdef __cplusplus
}
#endif
