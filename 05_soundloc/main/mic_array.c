#include "mic_array.h"

#include <string.h>

#include "driver/i2s_std.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define BLOCK_BYTES  (MIC_BLOCK_FRAMES * 2 * (int)sizeof(int32_t))

static const char *TAG = "mic";

static i2s_chan_handle_t s_rx_a;        /* I2S0 主设备，采集 SD_A (M0/M1) */
#if MIC_HAS_PORT_B
static i2s_chan_handle_t s_rx_b;        /* I2S1 从设备，采集 SD_B (M2/M3) */
#endif

static int32_t s_buf_a[BLOCK_BYTES / (int)sizeof(int32_t)] __attribute__((aligned(4)));
#if MIC_HAS_PORT_B
static int32_t s_buf_b[BLOCK_BYTES / (int)sizeof(int32_t)] __attribute__((aligned(4)));
#endif
static int32_t s_ch[MIC_NUM][MIC_BLOCK_FRAMES];
static const int32_t *s_ch_ptr[MIC_NUM];

static mic_block_cb_t s_cb;
static TaskHandle_t s_task;
static volatile int64_t s_last_block_us;   /* 最近一次成功取到音频块的时间，用于查"没时钟" */

/* --------------------------- 配置 --------------------------- */

static void fill_std_config(i2s_std_config_t *std, int pin_sd)
{
    memset(std, 0, sizeof(*std));
    std->clk_cfg = (i2s_std_clk_config_t)I2S_STD_CLK_DEFAULT_CONFIG(MIC_SAMPLE_RATE);
    std->slot_cfg = (i2s_std_slot_config_t)I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
        I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO);
    std->gpio_cfg.mclk = I2S_GPIO_UNUSED;
    std->gpio_cfg.bclk = (gpio_num_t)PIN_I2S_BCLK;
    std->gpio_cfg.ws = (gpio_num_t)PIN_I2S_WS;
    std->gpio_cfg.dout = I2S_GPIO_UNUSED;
    std->gpio_cfg.din = (gpio_num_t)pin_sd;
    std->gpio_cfg.invert_flags.mclk_inv = false;
    std->gpio_cfg.invert_flags.bclk_inv = false;
    std->gpio_cfg.invert_flags.ws_inv = false;
}

static esp_err_t chan_new(i2s_port_t port, i2s_role_t role, i2s_chan_handle_t *out)
{
    i2s_chan_config_t cfg = I2S_CHANNEL_DEFAULT_CONFIG(port, role);
    cfg.dma_desc_num = 4;
    cfg.dma_frame_num = MIC_BLOCK_FRAMES;
    cfg.auto_clear_after_cb = false;
    cfg.auto_clear_before_cb = false;
    return i2s_new_channel(&cfg, NULL, out);
}

/* --------------------------- 采集任务 --------------------------- */

static void mic_task(void *arg)
{
    (void)arg;

    while (1) {
        size_t got = 0;

        esp_err_t err;

#if MIC_HAS_PORT_B
        /* 先读从设备（I2S1），它的数据要等主机把时钟送过来才到 */
        err = i2s_channel_read(s_rx_b, s_buf_b, BLOCK_BYTES, &got, portMAX_DELAY);
        if (err != ESP_OK || got != BLOCK_BYTES) {
            ESP_LOGW(TAG, "读 B 失败 err=%d got=%u", err, (unsigned)got);
            continue;
        }
#endif

        err = i2s_channel_read(s_rx_a, s_buf_a, BLOCK_BYTES, &got, portMAX_DELAY);
        if (err != ESP_OK || got != BLOCK_BYTES) {
            ESP_LOGW(TAG, "读 A 失败 err=%d got=%u", err, (unsigned)got);
            continue;
        }

        /* 32bit 槽内左对齐的 24bit 数据 -> >>8 得到 24bit 有符号样本 */
        for (int i = 0; i < MIC_BLOCK_FRAMES; i++) {
            s_ch[0][i] = s_buf_a[2 * i]      >> 8;
#if MIC_NUM > 1
            s_ch[1][i] = s_buf_a[2 * i + 1]  >> 8;
#endif
#if MIC_HAS_PORT_B
            s_ch[2][i] = s_buf_b[2 * i]      >> 8;
            s_ch[3][i] = s_buf_b[2 * i + 1]  >> 8;
#endif
        }

        s_last_block_us = esp_timer_get_time();

        if (s_cb) {
            s_cb(s_ch_ptr, MIC_BLOCK_FRAMES);
        }
    }
}

int64_t mic_array_last_block_us(void)
{
    return s_last_block_us;
}

/* --------------------------- 初始化 --------------------------- */

esp_err_t mic_array_init(mic_block_cb_t cb)
{
    s_cb = cb;
    for (int c = 0; c < MIC_NUM; c++) {
        s_ch_ptr[c] = s_ch[c];
    }

    i2s_std_config_t std;

    /* ---- I2S0: 主设备，输出 BCLK/WS，接收 SD_A ---- */
    ESP_RETURN_ON_ERROR(chan_new(I2S_NUM_0, I2S_ROLE_MASTER, &s_rx_a), TAG, "new I2S0");
    fill_std_config(&std, PIN_I2S_SD_A);
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_rx_a, &std), TAG, "init I2S0");

#if MIC_HAS_PORT_B
    /* ---- I2S1: 从设备，BCLK/WS 与 I2S0 共用同一组引脚，接收 SD_B ---- */
    ESP_RETURN_ON_ERROR(chan_new(I2S_NUM_1, I2S_ROLE_SLAVE, &s_rx_b), TAG, "new I2S1");
    fill_std_config(&std, PIN_I2S_SD_B);
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(s_rx_b, &std), TAG, "init I2S1");

    /* 关键：先使能从设备，再使能主设备。
     * 这样两条链路都从主机产生的第一个 WS 帧开始计数，帧偏移为 0。 */
    ESP_RETURN_ON_ERROR(i2s_channel_enable(s_rx_b), TAG, "enable I2S1");
#endif
    ESP_RETURN_ON_ERROR(i2s_channel_enable(s_rx_a), TAG, "enable I2S0");

    if (xTaskCreate(mic_task, "mic", 8192, NULL, 6, &s_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(TAG, "%d 路麦克风 @%d Hz: BCLK=%d WS=%d SD_A=%d%s",
             MIC_NUM, MIC_SAMPLE_RATE, PIN_I2S_BCLK, PIN_I2S_WS, PIN_I2S_SD_A,
             MIC_HAS_PORT_B ? " SD_B=GPIO10" : " (SD_B 未启用)");
    return ESP_OK;
}
