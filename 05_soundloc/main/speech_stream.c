#include "speech_stream.h"

#include <stdbool.h>
#include <stdatomic.h>
#include <stdio.h>
#include <unistd.h>

#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "mbedtls/base64.h"

typedef struct {
    uint32_t sequence;
    int16_t samples[MIC_BLOCK_FRAMES][2];
} speech_block_t;

static QueueHandle_t audio_queue;
static atomic_bool streaming;

static void stream_task(void *arg)
{
    (void)arg;
    int64_t deadline = 0;
    bool stereo = false;
    speech_block_t block;
    int16_t mono[MIC_BLOCK_FRAMES];
    unsigned char encoded[4 * ((sizeof(block.samples) + 2) / 3) + 1];
    for (;;) {
        char commands[16];
        /* The default USB Serial/JTAG console reads without blocking. */
        ssize_t count = read(STDIN_FILENO, commands, sizeof(commands));
        for (ssize_t index = 0; index < count; ++index) {
            if (commands[index] == '~') {
                deadline = esp_timer_get_time() + 3000000;
            } else if (commands[index] == '+') {
                stereo = true;
                deadline = esp_timer_get_time() + 3000000;
            } else if (commands[index] == '!') {
                stereo = false;
                deadline = 0;
            }
        }
        bool enabled = esp_timer_get_time() < deadline;
        atomic_store(&streaming, enabled);
        if (!enabled) {
            stereo = false;
        }
        if (xQueueReceive(audio_queue, &block, pdMS_TO_TICKS(20)) != pdTRUE || !enabled) {
            continue;
        }
        const unsigned char *pcm = (const unsigned char *)block.samples;
        size_t pcm_bytes = sizeof(block.samples);
        if (!stereo) {
            for (int i = 0; i < MIC_BLOCK_FRAMES; ++i) {
                mono[i] = (int16_t)(((int32_t)block.samples[i][0] + block.samples[i][1]) >> 1);
            }
            pcm = (const unsigned char *)mono;
            pcm_bytes = sizeof(mono);
        }
        size_t length;
        if (mbedtls_base64_encode(encoded, sizeof(encoded), &length, pcm, pcm_bytes) == 0) {
            printf("AUDIO%d %lu %.*s\n", stereo ? 2 : 1, (unsigned long)block.sequence,
                   (int)length, (const char *)encoded);
        }
    }
}

void speech_stream_init(void)
{
    audio_queue = xQueueCreate(8, sizeof(speech_block_t));
    if (!audio_queue || xTaskCreate(stream_task, "speech_stream", 6144, NULL, 4, NULL) != pdPASS) {
        ESP_LOGW("speech", "无法启动语音串口传输");
    }
}

void speech_stream_submit(const int32_t *const channels[MIC_NUM], int frames)
{
    static uint32_t sequence;
    if (!atomic_load(&streaming) || frames != MIC_BLOCK_FRAMES) {
        return;
    }
    speech_block_t block = {.sequence = sequence++};
    for (int index = 0; index < frames; ++index) {
        /* Interleave samples captured in the same I2S frame. */
        block.samples[index][0] = (int16_t)(channels[0][index] >> 8);
        block.samples[index][1] = (int16_t)(channels[1][index] >> 8);
    }
    xQueueSend(audio_queue, &block, 0);
}
