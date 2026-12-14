/* 4 路 ICS-43434 采集：I2S0(主) + I2S1(从) 共享 BCLK/WS */
#pragma once

#include <stdint.h>

#include "app_config.h"
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 每个 block 回调一次，ch[c] 指向第 c 个麦克风的 frames 个 24bit 左对齐样本
 * 通道顺序: M0 = I2S0 左, M1 = I2S0 右, M2 = I2S1 左, M3 = I2S1 右
 * 回调在采集任务里执行，不要在里面长时间阻塞。 */
typedef void (*mic_block_cb_t)(const int32_t *const ch[MIC_NUM], int frames);

esp_err_t mic_array_init(mic_block_cb_t cb);

/* 最近一次成功取到音频块的时间 (us, esp_timer 计时)；0 表示还没取到过。
 * 用来判断"时钟没出来 / 数据线没接"，主循环里超时打印告警。 */
int64_t mic_array_last_block_us(void);

#ifdef __cplusplus
}
#endif
