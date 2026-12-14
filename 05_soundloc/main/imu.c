#include "imu.h"

#include <math.h>
#include <string.h>

#include "app_config.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "bmi270.h"
#include "bmi2.h"

#ifndef BMI2_E_COM_FAIL
#define BMI2_E_COM_FAIL (-5)
#endif

#define DEG2RAD        0.017453292519943f
#define ACC_LSB_PER_G  8192.0f          /* ±4 g */
#define GYR_LSB_PER_DPS 32.768f         /* ±1000 dps */

static const char *TAG = "imu";

static struct bmi2_dev s_dev;
static i2c_master_bus_handle_t s_bus;
static i2c_master_dev_handle_t s_i2c;
static imu_cb_t s_cb;
static TaskHandle_t s_task;

static imu_sample_t s_latest;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

/* 芯片坐标 -> 设备坐标 (+x 右 / +y 前 / +z 上) */
static const float k_map[3][3] = IMU_AXIS_MAP;

/* --------------------------- I2C 适配层 --------------------------- */

static int s_i2c_ok, s_i2c_err;
static uint8_t s_err_reg;
static int s_err_len, s_err_write;

static int8_t i2c_note(bool is_write, uint8_t reg, uint32_t len, esp_err_t err)
{
    if (err == ESP_OK) {
        s_i2c_ok++;
        return BMI2_OK;
    }
    if (s_i2c_err == 0) {
        s_err_reg = reg;
        s_err_len = (int)len;
        s_err_write = is_write ? 1 : 0;
    }
    s_i2c_err++;
    return BMI2_E_COM_FAIL;
}

/* 总线卡死（SDA/SCL 被拉低、上拉太弱）时复位一次再重试 */
static esp_err_t i2c_xfer_read(uint8_t reg, uint8_t *data, uint32_t len)
{
    esp_err_t err = i2c_master_transmit_receive(s_i2c, &reg, 1, data, len, 100);
    if (err != ESP_OK) {
        i2c_master_bus_reset(s_bus);
        vTaskDelay(pdMS_TO_TICKS(2));
        err = i2c_master_transmit_receive(s_i2c, &reg, 1, data, len, 100);
    }
    return err;
}

/* 上电自检：连续读 20 次 chip_id，看看通信稳不稳 */
static void i2c_selftest(void)
{
    int ok = 0;
    uint8_t last = 0;
    for (int i = 0; i < 20; i++) {
        uint8_t reg = 0x00;
        uint8_t v = 0;
        if (i2c_xfer_read(reg, &v, 1) == ESP_OK) {
            last = v;
            if (v == 0x24) {
                ok++;
            }
        }
        vTaskDelay(pdMS_TO_TICKS(5));
    }
    ESP_LOGW(TAG, "I2C 自检: 20 次读 chip_id, 成功 %d 次 (最后一次=0x%02X)", ok, last);
    if (ok == 0) {
        ESP_LOGW(TAG, "  传感器完全没有应答，跳过压力测试。先查: 传感器 VDD/VDDIO 是否上电(3.3V)、"
                      "GND 是否共地、SDA(GPIO%d) 与 SCL(GPIO%d) 是否接反", PIN_IMU_SDA, PIN_IMU_SCL);
        return;
    }
    if (ok < 20) {
        ESP_LOGW(TAG, "  通信不稳: 重点查 SDA/SCL 杜邦线接触、4.7k 上拉、是否和 I2S 共地");
    }

    /* 原始质量统计：不做任何重试，看错误类型分布 */
    int n_ok = 0, n_to = 0, n_is = 0, n_other = 0;
    for (int i = 0; i < 200; i++) {
        uint8_t reg = 0x00;
        uint8_t v = 0;
        esp_err_t e = i2c_master_transmit_receive(s_i2c, &reg, 1, &v, 1, 20);
        if (e == ESP_OK) {
            /* 只有读到 0x24 才算真通，否则是"驱动说成功、数据是垃圾" */
            if (v == 0x24) {
                n_ok++;
            } else {
                n_other++;
            }
        } else if (e == ESP_ERR_TIMEOUT) {
            n_to++;
        } else if (e == ESP_ERR_INVALID_STATE) {
            n_is++;
        } else {
            n_other++;
        }
        esp_rom_delay_us(200);
    }
    ESP_LOGW(TAG, "I2C 压力测试 200 次: OK=%d 超时=%d 总线状态错=%d 其他=%d",
             n_ok, n_to, n_is, n_other);
}

static int8_t bmi_i2c_read(uint8_t reg, uint8_t *data, uint32_t len, void *intf_ptr)
{
    (void)intf_ptr;
    const esp_err_t err = i2c_xfer_read(reg, data, len);
    return i2c_note(false, reg, len, err);
}

static int8_t bmi_i2c_write(uint8_t reg, const uint8_t *data, uint32_t len, void *intf_ptr)
{
    i2c_master_dev_handle_t d = (i2c_master_dev_handle_t)intf_ptr;
    uint8_t buf[65];
    if (len > 64) {
        return BMI2_E_COM_FAIL;
    }
    buf[0] = reg;
    memcpy(&buf[1], data, len);
    const esp_err_t err = i2c_master_transmit(d, buf, len + 1, 100);
    return i2c_note(true, reg, len, err);
}

static void bmi_delay_us(uint32_t period, void *intf_ptr)
{
    (void)intf_ptr;
    if (period < 1000) {
        esp_rom_delay_us(period);
    } else {
        vTaskDelay(pdMS_TO_TICKS((period + 999) / 1000));
    }
}

/* I2C 总线扫描：初始化失败时打印总线上到底挂着哪些地址，方便查接线 */
static void i2c_scan_bus(void)
{
    /* 注意：不能用 i2c_master_probe()，它和本工程用的异步队列通道不兼容，
     * 混用会把驱动卡死。这里统一用 transmit_receive 读 0x00 判断有没有 ACK。 */
    int found = 0;
    for (uint8_t a = 0x08; a < 0x78; a++) {
        i2c_master_dev_handle_t dev = NULL;
        i2c_device_config_t cfg = {
            .dev_addr_length = I2C_ADDR_BIT_LEN_7,
            .device_address  = a,
            .scl_speed_hz    = IMU_I2C_HZ,
        };
        if (i2c_master_bus_add_device(s_bus, &cfg, &dev) != ESP_OK) {
            continue;
        }
        uint8_t reg = 0x00, v = 0;
        if (i2c_master_transmit_receive(dev, &reg, 1, &v, 1, 20) == ESP_OK) {
            ESP_LOGW(TAG, "  I2C 扫描: 地址 0x%02X 有应答%s", a,
                     (a == IMU_I2C_ADDR) ? " (就是 BMI270)" : "");
            found++;
        }
        i2c_master_bus_rm_device(dev);
    }
    if (found == 0) {
        ESP_LOGW(TAG, "  I2C 扫描: 0x08~0x77 全部无应答 -> 检查 SDA(GPIO%d)/SCL(GPIO%d) 是否接反、"
                      "传感器 VDD/VDDIO 是否上电、SDA/SCL 是否各有 4.7k 上拉到 3V3",
                 PIN_IMU_SDA, PIN_IMU_SCL);
    }
}

/* 直接读寄存器：判断是"读不到"还是"读到了但不是 BMI270" */
static void i2c_diag(void)
{
    uint8_t reg = 0x00;
    uint8_t v = 0;
    esp_err_t e = i2c_master_transmit_receive(s_i2c, &reg, 1, &v, 1, 100);
    ESP_LOGW(TAG, "  diag %dkHz: 读寄存器 0x00 -> %s, chip_id=0x%02X",
             (int)(IMU_I2C_HZ / 1000), esp_err_to_name(e), v);

    if (e != ESP_OK) {
        /* 再用 20ms 超时重试一次，区分"总线卡"还是"从机不应答" */
        v = 0;
        esp_err_t e2 = i2c_master_transmit_receive(s_i2c, &reg, 1, &v, 1, 20);
        ESP_LOGW(TAG, "  diag 重试(20ms): %s, chip_id=0x%02X", esp_err_to_name(e2), v);
        e = e2;
    }

    if (e == ESP_OK) {
        if (v != 0x24) {
            ESP_LOGW(TAG, "  chip_id=0x%02X 不是 BMI270 的 0x24 (BMI160=0xD1/BMI260=0x24 需看 PID)", v);
        }
        /* 软复位后再读一次 */
        const uint8_t rst[2] = {0x7E, 0xB6};
        esp_err_t er = i2c_master_transmit(s_i2c, rst, 2, 100);
        vTaskDelay(pdMS_TO_TICKS(60));
        v = 0;
        esp_err_t e3 = i2c_master_transmit_receive(s_i2c, &reg, 1, &v, 1, 100);
        ESP_LOGW(TAG, "  软复位 0x7E=0xB6 -> %s, 复位后 chip_id=0x%02X",
                 esp_err_to_name(er), v);
        if (e3 != ESP_OK) {
            ESP_LOGW(TAG, "  复位后读不到: 线太长/上拉太弱/共用总线被别的从机拉住");
        }
    }
}

/* --------------------------- 中断与任务 --------------------------- */

static void IRAM_ATTR imu_int_isr(void *arg)
{
    BaseType_t woken = pdFALSE;
    TaskHandle_t t = (TaskHandle_t)arg;
    if (t) {
        vTaskNotifyGiveFromISR(t, &woken);
    }
    if (woken == pdTRUE) {
        portYIELD_FROM_ISR();
    }
}
static void imu_task(void *arg)
{
    (void)arg;

    while (1) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(200));

        struct bmi2_sens_data d;
        if (bmi2_get_sensor_data(&d, &s_dev) != BMI2_OK) {
            continue;
        }

        const int64_t t = esp_timer_get_time();

        /* 原始计数 -> 物理量 */
        const float raw_acc[3] = {
            (float)d.acc.x / ACC_LSB_PER_G,
            (float)d.acc.y / ACC_LSB_PER_G,
            (float)d.acc.z / ACC_LSB_PER_G,
        };
        const float raw_gyr[3] = {
            (float)d.gyr.x / GYR_LSB_PER_DPS * DEG2RAD,
            (float)d.gyr.y / GYR_LSB_PER_DPS * DEG2RAD,
            (float)d.gyr.z / GYR_LSB_PER_DPS * DEG2RAD,
        };

        imu_sample_t s;
        for (int r = 0; r < 3; r++) {
            s.acc[r] = k_map[r][0] * raw_acc[0] + k_map[r][1] * raw_acc[1] + k_map[r][2] * raw_acc[2];
            s.gyr[r] = k_map[r][0] * raw_gyr[0] + k_map[r][1] * raw_gyr[1] + k_map[r][2] * raw_gyr[2];
        }
        s.t_us = t;

        portENTER_CRITICAL(&s_mux);
        s_latest = s;
        portEXIT_CRITICAL(&s_mux);

        if (s_cb) {
            s_cb(&s);
        }
    }
}

bool imu_latest(imu_sample_t *out)
{
    if (!out) {
        return false;
    }
    portENTER_CRITICAL(&s_mux);
    *out = s_latest;
    portEXIT_CRITICAL(&s_mux);
    return true;
}

/* --------------------------- 初始化 --------------------------- */

static esp_err_t bmi_setup(void)
{
    s_dev.intf = BMI2_I2C_INTF;
    s_dev.intf_ptr = s_i2c;
    s_dev.read = bmi_i2c_read;
    s_dev.write = bmi_i2c_write;
    s_dev.delay_us = bmi_delay_us;
    s_dev.read_write_len = 32;
    s_dev.config_file_ptr = NULL;
    s_dev.dummy_byte = 0;

    int8_t rslt = bmi270_init(&s_dev);
    if (rslt != BMI2_OK) {
        ESP_LOGE(TAG, "bmi270_init 失败: %d (检查 I2C 接线/地址 0x%02X)", rslt, IMU_I2C_ADDR);
        ESP_LOGW(TAG, "  CHIP_ID=0x%02X 驱动内记录 chip_id=0x%02X BMI2_OK=%d INTF_SUCCESS=%d",
                 BMI270_CHIP_ID, s_dev.chip_id, (int)BMI2_OK, (int)BMI2_INTF_RET_SUCCESS);
        i2c_scan_bus();
        i2c_diag();
        ESP_LOGW(TAG, "  I2C 统计: 成功 %d 次, 失败 %d 次; 首次失败 %s reg=0x%02X len=%d",
                 s_i2c_ok, s_i2c_err, s_err_write ? "写" : "读", s_err_reg, s_err_len);
        return ESP_FAIL;
    }
    ESP_LOGI(TAG, "BMI270 初始化完成，chip_id=0x%02X", s_dev.chip_id);

    struct bmi2_sens_config cfg[2];
    memset(cfg, 0, sizeof(cfg));
    cfg[0].type = BMI2_ACCEL;
    cfg[0].cfg.acc.odr = BMI2_ACC_ODR_400HZ;
    cfg[0].cfg.acc.range = BMI2_ACC_RANGE_4G;
    cfg[0].cfg.acc.bwp = BMI2_ACC_NORMAL_AVG4;
    cfg[0].cfg.acc.filter_perf = BMI2_PERF_OPT_MODE;

    cfg[1].type = BMI2_GYRO;
    cfg[1].cfg.gyr.odr = BMI2_GYR_ODR_400HZ;
    cfg[1].cfg.gyr.range = BMI2_GYR_RANGE_1000;
    cfg[1].cfg.gyr.bwp = BMI2_GYR_NORMAL_MODE;
    cfg[1].cfg.gyr.noise_perf = BMI2_POWER_OPT_MODE;
    cfg[1].cfg.gyr.filter_perf = BMI2_PERF_OPT_MODE;

    rslt = bmi270_set_sensor_config(cfg, 2, &s_dev);
    if (rslt != BMI2_OK) {
        ESP_LOGE(TAG, "set_sensor_config 失败: %d", rslt);
        return ESP_FAIL;
    }

    uint8_t sens_list[2] = {BMI2_ACCEL, BMI2_GYRO};
    rslt = bmi270_sensor_enable(sens_list, 2, &s_dev);
    if (rslt != BMI2_OK) {
        ESP_LOGE(TAG, "sensor_enable 失败: %d", rslt);
        return ESP_FAIL;
    }

    /* INT1：推挽、高有效、非锁存 */
    struct bmi2_int_pin_config int_cfg;
    memset(&int_cfg, 0, sizeof(int_cfg));
    int_cfg.pin_type = BMI2_INT1;
    int_cfg.int_latch = BMI2_INT_NON_LATCH;
    int_cfg.pin_cfg[0].lvl = BMI2_INT_ACTIVE_HIGH;
    int_cfg.pin_cfg[0].od = BMI2_INT_PUSH_PULL;
    int_cfg.pin_cfg[0].output_en = BMI2_INT_OUTPUT_ENABLE;
    int_cfg.pin_cfg[1] = int_cfg.pin_cfg[0];
    rslt = bmi2_set_int_pin_config(&int_cfg, &s_dev);
    if (rslt != BMI2_OK) {
        ESP_LOGW(TAG, "set_int_pin_config: %d", rslt);
    }

    /* data-ready 映射到 INT1 */
    rslt = bmi2_map_data_int(BMI2_DRDY_INT, BMI2_INT1, &s_dev);
    if (rslt != BMI2_OK) {
        ESP_LOGW(TAG, "map_data_int: %d", rslt);
    }
    return ESP_OK;
}

esp_err_t imu_init(imu_cb_t cb)
{
    s_cb = cb;

    i2c_master_bus_config_t bus_cfg = {
        .i2c_port = I2C_NUM_0,
        .sda_io_num = (gpio_num_t)PIN_IMU_SDA,
        .scl_io_num = (gpio_num_t)PIN_IMU_SCL,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
        .intr_priority = 0,
        .trans_queue_depth = 0,   /* 0 = 纯同步 API，避开实验性的异步通道 */
        .flags.enable_internal_pullup = true,
    };
    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&bus_cfg, &s_bus), TAG, "i2c_new_master_bus");

    i2c_device_config_t dev_cfg = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7,
        .device_address = IMU_I2C_ADDR,
        .scl_speed_hz = IMU_I2C_HZ,
    };
    ESP_RETURN_ON_ERROR(i2c_master_bus_add_device(s_bus, &dev_cfg, &s_i2c), TAG, "add_device");

    i2c_selftest();

    ESP_RETURN_ON_ERROR(bmi_setup(), TAG, "bmi_setup");

    /* 中断引脚 */
    gpio_config_t io = {
        .pin_bit_mask = (1ULL << PIN_IMU_INT1),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_ENABLE,
        .intr_type = GPIO_INTR_POSEDGE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&io), TAG, "gpio_config");

    static bool s_isr_installed = false;
    if (!s_isr_installed) {
        ESP_RETURN_ON_ERROR(gpio_install_isr_service(0), TAG, "isr_service");
        s_isr_installed = true;
    }

    if (xTaskCreate(imu_task, "imu", 4096, NULL, 12, &s_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_RETURN_ON_ERROR(gpio_isr_handler_add((gpio_num_t)PIN_IMU_INT1, imu_int_isr, (void *)s_task),
                        TAG, "isr_handler_add");

    ESP_LOGI(TAG, "IMU 任务启动: %d Hz, SDA=%d SCL=%d INT1=%d",
             IMU_ODR_HZ, PIN_IMU_SDA, PIN_IMU_SCL, PIN_IMU_INT1);
    return ESP_OK;
}
