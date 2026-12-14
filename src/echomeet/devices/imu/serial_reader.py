"""WT901C-TTL 串口流实现（P3/G2）。

接口合同见 ``devices/imu/stream.py::ImuStream``；协议解码见 ``protocol.py``，
增量解析见 ``parser.py``。

硬件前提（接入前必须人工核对，代码不做任何假设性自动配置）：
- **电平**：WT901C *-TTL* 是 3.3V/5V TTL 电平，必须经 USB-TTL 转换板接 PC，
  不能把 TTL 直接接到 RS-232 电平口；
- **接线**：模块 TX -> 转接板 RX、模块 RX -> 转接板 TX、GND 共地；
  供电电压按具体产品说明（常见 3.3–5V），**不要**把 5V 灌到 3.3V-only 板；
- **波特率**：默认 115200（官方默认），实际值须与传感器出厂/上一次配置一致；
- **不自动写入**：本实现只读。任何修改设备寄存器（输出内容/速率/波特率/归零）
  都必须由用户显式确认后另行执行，见 ``protocol.RegisterWrite``。

线程模型：``read_sample`` 是阻塞读取，供工作线程调用；Qt 主线程只消费样本。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from echomeet.core.errors import DeviceError
from echomeet.core.settings import ImuSettings
from echomeet.core.timebase import now_monotonic_ns
from echomeet.devices.imu.calibration import ImuMount, ZeroCalibration, compute_zero_calibration
from echomeet.devices.imu.parser import IncrementalWitFrameParser
from echomeet.devices.imu.protocol import UNLOCK_COMMAND, SAVE_COMMAND, RegisterWrite
from echomeet.devices.imu.stream import ImuSample, ImuStream, ParserStats


@dataclass(frozen=True)
class ImuReadResult:
    """带时间戳与来源标注的一次读取结果（G2 验收证据字段）。"""

    sample: ImuSample
    host_monotonic_ns: int
    device_yaw_deg: float
    head_yaw_deg: float


@dataclass
class ConnectionStats:
    """串口连接健康度（用于 G2 报告与 UI 设备状态）。"""

    opened_at_ns: int = 0
    bytes_read: int = 0
    samples: int = 0
    read_timeouts: int = 0
    reconnect_count: int = 0
    last_error: str = ""
    parser: ParserStats = field(default_factory=ParserStats)

    def describe(self) -> str:
        return (
            f"已读 {self.bytes_read} 字节 / {self.samples} 帧姿态，"
            f"超时 {self.read_timeouts} 次，重连 {self.reconnect_count} 次，"
            f"校验错 {self.parser.checksum_errors} 个，"
            f"正常帧 {self.parser.frames_ok} 个"
            + (f"，最近错误：{self.last_error}" if self.last_error else "")
        )


class Wt901cImuStream(ImuStream):
    """WT901C-TTL 的真实串口实现。

    只读设计：``open`` 只打开端口与解析器，不会向设备写任何配置。
    归零（``zero_heading``）默认是**软件归零**（在本地减去偏移），
    不写设备寄存器 —— 这样既满足"归零方式可追溯"，又避免擅自改设备状态。
    """

    def __init__(
        self,
        mount: ImuMount | None = None,
        read_chunk: int = 64,
    ) -> None:
        if read_chunk < 1:
            raise DeviceError(f"read_chunk 必须为正整数：{read_chunk}")
        self._mount = mount or ImuMount()
        self._read_chunk = read_chunk
        self._serial = None
        self._parser = IncrementalWitFrameParser()
        self._settings: ImuSettings | None = None
        self._stats = ConnectionStats()
        self._zero: ZeroCalibration | None = None
        self._zero_pending: list[float] = []
        self._pending: list[ImuSample] = []

    # ---- 属性 ----

    @property
    def is_open(self) -> bool:
        return self._serial is not None and bool(getattr(self._serial, "is_open", False))

    @property
    def mount(self) -> ImuMount:
        return self._mount

    @property
    def zero_calibration(self) -> ZeroCalibration | None:
        """当前归零记录；None 表示未归零（此时 head yaw == 设备 yaw）。"""
        return self._zero

    @property
    def stats(self) -> ConnectionStats:
        self._stats.parser = self._parser.stats()
        return self._stats

    def parser_stats(self) -> ParserStats:
        return self._parser.stats()

    # ---- 生命周期 ----

    def open(self, settings: ImuSettings) -> None:
        """打开串口。端口为空或不存在时显式报错，不静默降级。"""
        port = (settings.port or "").strip()
        if not port:
            raise DeviceError(
                "未指定 IMU 串口（P3/G2）：请在 configs/default.toml 的 "
                "[devices.imu] port 填入实际 COM 口，或设置环境变量 "
                "ECHOMEET_IMU_PORT。接入前请核对 TTL 电平与接线。"
            )
        try:
            import serial  # 延迟导入：无 pyserial 也能 import 本模块
        except Exception as exc:  # pragma: no cover - 环境问题
            raise DeviceError(f"pyserial 不可用：{exc}") from exc

        try:
            available = [p.device for p in serial.tools.list_ports.comports()]
        except Exception:
            available = []

        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=settings.baudrate,
                timeout=0.1,
                write_timeout=0.1,
            )
        except Exception as exc:
            hint = f"（当前可用串口：{'、'.join(available) or '无'}）" if available else ""
            raise DeviceError(
                f"打开 IMU 串口 {port} @ {settings.baudrate} 失败：{exc}{hint}；"
                "请确认设备已接入、驱动正常、端口未被其他程序占用"
            ) from exc

        self._settings = settings
        self._parser.reset()
        self._stats = ConnectionStats(opened_at_ns=now_monotonic_ns())
        self._pending.clear()
        self._zero = None
        self._zero_pending.clear()

    def read_sample(self, timeout_s: float) -> ImuSample | None:
        """读取一个姿态采样；超时返回 None（不抛循环异常）。

        超时只累计统计，不视为错误；真正的读取异常会抛出 DeviceError，
        由调用方决定是否重连（避免在循环里静默吞掉断线）。
        """
        if not self.is_open or self._serial is None:
            raise DeviceError("IMU 串口未打开，不能读取（P3/G2）")
        if timeout_s <= 0:
            raise DeviceError(f"timeout_s 必须为正数：{timeout_s}")

        deadline = time.monotonic() + timeout_s
        while True:
            if self._pending:
                return self._pending.pop(0)
            try:
                chunk = self._serial.read(self._read_chunk)
            except Exception as exc:
                self._stats.last_error = str(exc)
                raise DeviceError(f"读取 IMU 串口失败：{exc}") from exc

            if chunk:
                self._stats.bytes_read += len(chunk)
                samples = self._parser.feed(chunk)
                if samples:
                    self._stats.samples += len(samples)
                    self._pending.extend(samples)
                continue

            # 无数据：判断是否超时
            if time.monotonic() >= deadline:
                self._stats.read_timeouts += 1
                return None

    def read_result(self, timeout_s: float) -> ImuReadResult | None:
        """读取一次带时间戳与头部 yaw 的完整结果（供记录/上报用）。"""
        sample = self.read_sample(timeout_s)
        if sample is None:
            return None
        _, _, head_yaw = self._mount.to_head_angles(
            sample.roll_deg, sample.pitch_deg, sample.yaw_deg
        )
        if self._zero is not None:
            head_yaw = self._zero.apply(head_yaw)
        return ImuReadResult(
            sample=sample,
            host_monotonic_ns=now_monotonic_ns(),
            device_yaw_deg=sample.yaw_deg,
            head_yaw_deg=head_yaw,
        )

    def close(self) -> None:
        """安全释放串口（Windows 上不释放会导致下次打开失败）。"""
        if self._serial is None:
            return
        try:
            self._serial.close()
        except Exception:  # noqa: BLE001 - 关闭失败不应阻断退出流程
            pass
        finally:
            self._serial = None

    # ---- 归零 ----

    def begin_zero_capture(self) -> None:
        """开始采集"面向正前方"的 yaw 样本（软件归零第一步）。"""
        self._zero_pending.clear()

    def add_zero_sample(self, yaw_deg: float) -> None:
        self._zero_pending.append(yaw_deg)

    def zero_heading(self) -> None:
        """完成软件归零：把已采集样本的圆周均值记为 0°。

        必须在 ``begin_zero_capture`` + 若干 ``add_zero_sample`` 之后调用；
        无样本时抛 DeviceError（不允许静默归零为 0）。

        说明：这是**软件归零**，不写 IMU 寄存器；设备侧归零需用户另行确认执行
        （官方寄存器 0x01 CALSW 或命令 FF AA 01 04 00）。
        """
        if not self._zero_pending:
            raise DeviceError(
                "软件归零失败：尚未采集静止样本。请先调用 begin_zero_capture() "
                "并采集若干帧（建议 >= 30 帧静止姿态）。"
            )
        self._zero = compute_zero_calibration(
            list(self._zero_pending), method="软件归零（静止样本圆周均值，未写设备寄存器）"
        )
        self._zero_pending.clear()

    def clear_zero(self) -> None:
        self._zero = None

    # ---- 设备侧写入（需用户显式确认）----

    def plan_device_zero(self) -> RegisterWrite:
        """生成"设备侧航向归零"的写入请求（**不执行**，供用户确认）。

        官方协议：CALSW 寄存器地址 0x01，bit[3:0]=0x04 表示"航向角归零"；
        执行前须先解锁（``UNLOCK_COMMAND``），执行后须保存（``SAVE_COMMAND``）。
        """
        return RegisterWrite(
            register=0x01,
            value=0x0004,
            reason="设备侧航向角归零（CALSW=4），需用户确认并备份当前设备配置",
        )

    def write_register(self, write: RegisterWrite, confirm: bool = False) -> None:
        """执行寄存器写入。

        默认 ``confirm=False`` 时**直接拒绝**：任何改设备状态的写操作都必须
        由用户显式确认（docs/03 约束 7：不擅自改串口或硬件永久配置）。
        """
        if not confirm:
            raise DeviceError(
                f"拒绝执行设备写入（{write.reason}）：硬件永久配置必须显式确认。"
                "确认无误后请传 confirm=True，并已备份设备当前配置。"
            )
        if not self.is_open or self._serial is None:
            raise DeviceError("串口未打开，不能写入寄存器")
        try:
            self._serial.write(UNLOCK_COMMAND)
            time.sleep(0.05)
            self._serial.write(write.to_command())
            time.sleep(0.05)
            self._serial.write(SAVE_COMMAND)
            self._serial.flush()
        except Exception as exc:
            raise DeviceError(f"写入寄存器失败：{exc}") from exc


def list_serial_ports() -> list[dict[str, str]]:
    """枚举串口（只读；用于 probe_imu 的用户选择提示）。"""
    try:
        from serial.tools import list_ports
    except Exception as exc:
        raise DeviceError(f"pyserial 不可用，无法枚举串口：{exc}") from exc

    result = []
    for port in list_ports.comports():
        result.append(
            {
                "device": port.device,
                "description": port.description or "",
                "hwid": port.hwid or "",
                "manufacturer": getattr(port, "manufacturer", "") or "",
            }
        )
    return result
