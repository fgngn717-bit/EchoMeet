"""麦克风阵列几何与声学传播模型（P4/G3）。

坐标约定（与 ``core.angles`` 一致，右手系）：
- 阵列坐标系 ``array``：x 向右，y 向左，z 向前（0° 正前，向左为正）；
- 声速 ``c = 343.0 m/s``（20 °C 干空气；**非**实测值，属工程近似常量）。

几何来源纪律：
- 几何必须由 ``ArrayGeometry.calibration_id`` 标识，且 ``channel_map_id`` 指向
  具体的通道身份表；
- **禁止**在代码里写死猜测几何。本模块只提供从标定文件读取几何的能力，
  以及一个明确标注为 ``sim-calib`` 的合成几何供离线测试使用。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

#: 声速（m/s，20 °C 干空气近似）
SOUND_SPEED_MPS = 343.0


@dataclass(frozen=True)
class MicPosition:
    """单个麦克风在阵列坐标系中的位置（米）。"""

    channel_index: int  # 1 基通道号
    x: float
    y: float
    z: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.z)

    def separation_from(self, other: "MicPosition") -> float:
        """与另一麦克风的间距（米）。"""
        dx = self.x - other.x
        dy = self.y - other.y
        dz = self.z - other.z
        return math.sqrt(dx * dx + dy * dy + dz * dz)


@dataclass(frozen=True)
class ArrayGeometry:
    """阵列几何（米；与标定 ID 绑定）。

    与 ``algorithms.doa.base.ArrayGeometry`` 同名不同层：本类提供**实装**能力
    （从标定文件加载、几何校验），base 中的是接口契约用的数据结构。
    """

    calibration_id: str
    channel_map_id: str
    mics: tuple[MicPosition, ...]
    verified: bool = False
    notes: str = ""

    @property
    def mic_count(self) -> int:
        return len(self.mics)

    @property
    def max_separation_m(self) -> float:
        """阵列最大间距（米），决定最大可测 TDOA。"""
        if len(self.mics) < 2:
            return 0.0
        return max(
            m1.separation_from(m2)
            for i, m1 in enumerate(self.mics)
            for m2 in self.mics[i + 1 :]
        )

    @property
    def max_tdoa_samples_hint(self) -> float:
        """最大可测时延（采样点），供估计器设上界。"""
        return self.max_separation_m / SOUND_SPEED_MPS

    def channel_positions(self) -> dict[int, tuple[float, float, float]]:
        return {m.channel_index: m.as_tuple() for m in self.mics}

    def validate(self) -> list[str]:
        """返回问题列表（空列表 = 通过）。"""
        problems: list[str] = []
        if len(self.mics) < 2:
            problems.append("几何至少需要 2 个麦克风")
        indices = [m.channel_index for m in self.mics]
        if len(set(indices)) != len(indices):
            problems.append(f"通道号重复：{indices}")
        if self.max_separation_m <= 0:
            problems.append("麦克风位置重合，间距为 0")
        if not self.verified:
            problems.append("该几何未标记为已实测核对（verified=false）")
        return problems

    def describe(self) -> str:
        lines = [
            f"阵列几何 {self.calibration_id}（通道表 {self.channel_map_id}）",
            f"  麦克风数：{self.mic_count}",
            f"  最大间距：{self.max_separation_m * 100:.2f} cm",
            f"  最大可测时延：{self.max_tdoa_samples_hint * 1000:.3f} ms"
            f"（声速 {SOUND_SPEED_MPS} m/s）",
            f"  已实测核对：{'是' if self.verified else '否'}",
        ]
        if self.notes:
            lines.append(f"  备注：{self.notes}")
        return "\n".join(lines)


def load_geometry(path: Path | str) -> ArrayGeometry:
    """从标定 JSON 加载阵列几何。

    期望结构::

        {
          "schema": "echomeet.array_geometry/1",
          "calibration_id": "hw-g1-2026xx",
          "channel_map_id": "xvf3800-6ch-v1",
          "verified": false,
          "notes": "…",
          "mics": [
            {"channel_index": 1, "x": 0.0, "y": 0.0, "z": 0.0},
            …
          ]
        }

    ``verified`` 字段默认为 false —— **几何文件本身不会自动变成"已验证"**，
    必须在实测确认通道身份与间距后由人工显式改写。
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != "echomeet.array_geometry/1":
        raise ValueError(f"几何文件 schema 不受支持：{data.get('schema')!r}")
    mics = tuple(
        MicPosition(
            channel_index=int(item["channel_index"]),
            x=float(item["x"]),
            y=float(item["y"]),
            z=float(item["z"]),
        )
        for item in data.get("mics", [])
    )
    return ArrayGeometry(
        calibration_id=str(data.get("calibration_id", "unknown")),
        channel_map_id=str(data.get("channel_map_id", "unknown")),
        mics=mics,
        verified=bool(data.get("verified", False)),
        notes=str(data.get("notes", "")),
    )


def save_geometry(geometry: ArrayGeometry, path: Path | str) -> None:
    """把几何写成标定 JSON（``verified`` 原样保留，不自动置真）。"""
    data = {
        "schema": "echomeet.array_geometry/1",
        "calibration_id": geometry.calibration_id,
        "channel_map_id": geometry.channel_map_id,
        "verified": geometry.verified,
        "notes": geometry.notes,
        "mics": [
            {
                "channel_index": m.channel_index,
                "x": m.x,
                "y": m.y,
                "z": m.z,
            }
            for m in geometry.mics
        ],
    }
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def linear_array(
    spacing_m: float,
    mic_count: int,
    calibration_id: str = "sim-calib-linear",
    channel_map_id: str = "sim",
    verified: bool = False,
) -> ArrayGeometry:
    """生成线性阵列几何（**合成几何**，仅供离线算法测试）。

    麦克风沿 **y 轴**（横向）等间距排布并关于原点对称 —— 因为方位角
    （0° 正前 = +z，向左 = +y）正是 y-z 平面内的角度，只有横向阵列才能
    分辨它。若沿 x 轴排布，方位角测量会完全退化（所有 TDOA 恒为 0）。

    ``calibration_id`` 默认以 ``sim-`` 开头，以便在任何报告里都能一眼看出
    这不是实测标定。
    """
    if mic_count < 2:
        raise ValueError("线性阵列至少需要 2 个麦克风")
    if spacing_m <= 0:
        raise ValueError(f"间距必须为正：{spacing_m}")
    mics = tuple(
        MicPosition(
            channel_index=i + 1,
            x=0.0,
            y=(i - (mic_count - 1) / 2.0) * spacing_m,
            z=0.0,
        )
        for i in range(mic_count)
    )
    return ArrayGeometry(
        calibration_id=calibration_id,
        channel_map_id=channel_map_id,
        mics=mics,
        verified=verified,
        notes="线性阵列（沿 y 横向排布；合成几何，sim-*；非实测标定）",
    )
