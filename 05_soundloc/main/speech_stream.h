#pragma once

#include <stdint.h>

#include "app_config.h"

void speech_stream_init(void);
void speech_stream_submit(const int32_t *const channels[MIC_NUM], int frames);
