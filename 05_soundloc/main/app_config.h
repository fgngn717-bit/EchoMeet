/*
 * 05_soundloc - 全局配置
 * 硬件: ESP32-S3-Zero + 4x ICS-43434 + BMI270
 *
 * 引脚分配总览（S3-Zero 只有 24 个可用 IO，注意避开下列“雷区”）:
 *   GPIO0   BOOT 键 / strapping        -> 不用
 *   GPIO3   strapping(JTAG_SEL)        -> 不用（复位电平会影响 USB-JTAG）
 *   GPIO19/20 USB D-/D+               -> 不用
 *   GPIO43/44 UART0 TX/RX             -> 不用
 *   GPIO21  板载 WS2812                -> 不用
 *   GPIO45  strapping(VDD_SPI 3.3V)    -> 绝对不要外接上拉
 *   GPIO33~37 未引出（Octal PSRAM 保留）
 */
#pragma once

/* ============================ 麦克风 / I2S ============================ */
/* 现在只接了两颗麦（M0/M1，都在 SD_A 上），所以这里是 2。
 * 以后 M2/M3 焊好、SD_B 接上 GPIO10 后，把这里改成 4 即可，
 * 其它代码不用动（几何参数会自动切换成 4 点阵）。 */
#ifndef MIC_NUM
#define MIC_NUM                 2           /* 2 = 只用 SD_A；4 = SD_A + SD_B */
#endif                                      /* PC 上跑 4 麦自测时用 -DMIC_NUM=4 覆盖 */
#define MIC_HAS_PORT_B          (MIC_NUM > 2)
#define MIC_SAMPLE_RATE         16000       /* 采样率 Hz */
#define MIC_BLOCK_FRAMES        256         /* 每次 DMA 读取帧数 (16 ms) */
#define MIC_WINDOW_FRAMES       512         /* DOA 分析窗长 (32 ms) */
#define MIC_HOP_BLOCKS          2           /* 每 N 个 block 跑一次 DOA (2 -> 32 ms 一次) */

/* 引脚：BCLK/WS 由 I2S0 主设备输出，I2S1 从设备在同一组线上接收。
 * 每条 SD 线上挂 2 颗 ICS-43434：LR 接 GND 的占左声道，接 VDD 的占右声道。
 */
#define PIN_I2S_BCLK            13
#define PIN_I2S_WS              12
#define PIN_I2S_SD_A            11          /* I2S0: M0(LR=GND) + M1(LR=VDD) */
#define PIN_I2S_SD_B            10          /* I2S1: M2(LR=GND) + M3(LR=VDD) */

/* ============================ BMI270 (I2C) ============================ */
#define PIN_IMU_SDA             9
#define PIN_IMU_SCL             8
#define PIN_IMU_INT1            7           /* data-ready 中断 */
#define PIN_IMU_INT2            6           /* 预留 */
#define IMU_I2C_ADDR            0x68        /* SDO 接地；若接 VDD 改成 0x69 */
#define IMU_I2C_HZ              100000      /* 杜邦线长/无外部上拉时 400k 会丢包，先用 100k */
#define IMU_ODR_HZ              400

/* ============================ 阵列几何 ============================
 * 设备坐标系: +x = 右, +y = 正前方, +z = 上
 * 单位 mm，原点取阵列中心。改结构以后只需要改这里。
 *
 * MIC_NUM = 2 : 两颗麦左右摆，沿 x 轴。只能测出"声音在左右轴上的分量"，
 *     前后是对称的（az 与 180°-az 分不开），要靠陀螺仪转头来解。
 *     间距越大角度越准：±60 mm（共 120 mm）是个折中，按你实际摆放填。
 * MIC_NUM = 4 : 扁四面体（强烈推荐）
 *     M0/M1/M2 在边长 50 mm 的等边三角形三个角，M3 在中心正上方 20 mm。
 */
#if MIC_NUM == 2
#define MIC_POS_MM_INIT  { {-60.0f, 0.0f, 0.0f},   /* M0 左 */ \
                           { 60.0f, 0.0f, 0.0f} }  /* M1 右 */
#define ARRAY_TETRA      0
#else
#define ARRAY_TETRA      1
#if ARRAY_TETRA
#define MIC_POS_MM_INIT  { {-25.0f, -14.434f,  0.0f},   /* M0 */ \
                           { 25.0f, -14.434f,  0.0f},   /* M1 */ \
                           {  0.0f,  28.868f,  0.0f},   /* M2 */ \
                           {  0.0f,   0.0f,   20.0f} }  /* M3 */
#else
#define MIC_POS_MM_INIT  { {-25.0f, -25.0f,  0.0f},     /* M0 */ \
                           { 25.0f, -25.0f,  0.0f},     /* M1 */ \
                           {-25.0f,  25.0f,  0.0f},     /* M2 */ \
                           { 25.0f,  25.0f,  0.0f} }    /* M3 */
#endif
#endif

/* ============================ DOA 参数 ============================ */
#define SOUND_SPEED_MPS         343.0f      /* 20 度干空气 */
/* 分析频带。上限必须低于无空间混叠频率 c/(2×间距)，否则方向会随机跳：
 *   2 麦 间距 120 mm -> 343/(2*0.12) ≈ 1430 Hz -> 取 1300
 *   4 麦 底面 50 mm  -> 343/(2*0.05) ≈ 3430 Hz -> 取 3400   */
#if MIC_NUM == 2
#define DOA_FMIN_HZ             400.0f
#define DOA_FMAX_HZ             1300.0f
#else
#define DOA_FMIN_HZ             300.0f
#define DOA_FMAX_HZ             3400.0f
#endif
#define DOA_PAIR_CONF_MIN       0.25f       /* 单对 TDOA 可用门限 */
#define DOA_RESID_MM_OK         15.0f       /* LS 残差良好门限 (mm) */
#define DOA_EVENT_RMS_DB        -40.0f      /* 电平超过它才当成"有声音"打事件行（安静环境约 -50） */
#define DOA_EVENT_CONF_MIN      0.45f       /* 事件行的置信度门限 */
#define DOA_HISTORY_MS          60000       /* 峰值保持时间 */

/* 跨通道帧偏移补偿（单位：采样）。
 * 正常情况下为 0：I2S1 先使能、I2S0 后使能，两条链路从同一组 WS 帧开始计时。
 * 如果日志里 residual 一直很大而 conf 很高，说明两路帧没对齐，
 * 可以在这里试 ±64（1 帧）或 ±128（2 帧）。
 */
#define I2S_TRIM_SAMPLES        0

/* ============================ BMI270 轴映射 ============================
 * 把芯片坐标映射到设备坐标 (+x 右 / +y 前 / +z 上)。
 * BMI270 丝印正放、器件坐标 +x 向右、+y 向前时，直通即可。
 * 如果你的板子是竖装或其他朝向，改下面的矩阵行即可。
 */
#define IMU_AXIS_MAP  { { 1.0f, 0.0f, 0.0f }, \
                        { 0.0f, 1.0f, 0.0f }, \
                        { 0.0f, 0.0f, 1.0f } }
