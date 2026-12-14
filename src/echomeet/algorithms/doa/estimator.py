"""GCC-PHAT 方向估计器实装（P4/G3）。

流程：
1. 帧窗切分（默认 1024 点，50% 重叠）；
2. 能量 VAD：全帧静音则直接返回 unknown；
3. 逐对 GCC-PHAT 求 TDOA（带物理上界）；
4. 多对融合：把各对 TDOA 与几何代入线性模型，用**最小二乘**解出单位方向向量；
5. 输出方位角（array 坐标系），并附可靠性与前后歧义标注。

诚实性（严格遵守路线图 G3）：
- 无法确定方向时 ``valid=False``、``azimuth_deg=None``，**不给随机方位**；
- ``reliability`` 是算法自报指标，未经标定**不是概率**；
- 几何通过 ``ArrayGeometry`` 显式传入，代码里不写死猜测几何；
- 合成已知时延测试通过 **≠** 实测通过；G1（真四麦）+ 人工真值才可宣称实测。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from echomeet.algorithms.doa.base import ArrayGeometry as GeometryContract
from echomeet.algorithms.doa.base import DoaEstimator, DoaResult
from echomeet.algorithms.doa.gcc_phat import (
    SOUND_SPEED_MPS,
    energy_vad,
    gcc_phat,
    max_lag_from_geometry,
)
from echomeet.algorithms.doa.geometry import ArrayGeometry, MicPosition
from echomeet.core.angles import wrap180

#: 算法版本号（改动算法语义时必须递增）
ALGORITHM_VERSION = "gcc-phat/0.1"


@dataclass
class DoaDiagnostics:
    """诊断信息（供实验记录与报告）。"""

    frames_processed: int = 0
    frames_vad_rejected: int = 0
    pairs_used: int = 0
    pairs_rejected: int = 0
    reasons: dict[str, int] = field(default_factory=dict)

    def note(self, reason: str) -> None:
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def describe(self) -> str:
        parts = [
            f"处理帧 {self.frames_processed}",
            f"VAD 拒绝 {self.frames_vad_rejected}",
            f"有效通道对 {self.pairs_used}",
            f"无效通道对 {self.pairs_rejected}",
        ]
        if self.reasons:
            detail = "，".join(f"{k}×{v}" for k, v in sorted(self.reasons.items()))
            parts.append(f"拒绝原因：{detail}")
        return "；".join(parts)


class GccPhatDoaEstimator(DoaEstimator):
    """GCC-PHAT 多通道方向估计器。"""

    def __init__(
        self,
        frame_samples: int = 1024,
        hop_ratio: float = 0.5,
        vad_threshold_dbfs: float = -50.0,
        min_pair_reliability: float = 0.15,
    ) -> None:
        if frame_samples < 64:
            raise ValueError(f"帧长过短：{frame_samples}")
        if not 0.0 < hop_ratio <= 1.0:
            raise ValueError(f"重叠比例必须在 (0,1)：{hop_ratio}")
        self._frame_samples = frame_samples
        self._hop_ratio = hop_ratio
        self._vad_threshold_dbfs = vad_threshold_dbfs
        self._min_pair_reliability = min_pair_reliability

        self._geometry: ArrayGeometry | None = None
        self._contract: GeometryContract | None = None
        self._sample_rate_hz = 0
        self._max_lag = 0
        self._diagnostics = DoaDiagnostics()
        self._last_result: DoaResult | None = None

    # ---- 配置 ----

    def configure(self, geometry, sample_rate_hz: int) -> None:
        """绑定阵列几何与采样率。

        接受两种几何：
        - :class:`echomeet.algorithms.doa.geometry.ArrayGeometry`（实装版，带 verified）；
        - :class:`echomeet.algorithms.doa.base.ArrayGeometry`（契约版）。
        """
        if sample_rate_hz <= 0:
            raise ValueError(f"采样率必须为正：{sample_rate_hz}")

        if isinstance(geometry, ArrayGeometry):
            real = geometry
        else:
            # 契约版：只给 (x, y, z) 三元组，按 1 基通道号排列
            mics = tuple(
                MicPosition(channel_index=i + 1, x=p[0], y=p[1], z=p[2])
                for i, p in enumerate(geometry.positions)
            )
            real = ArrayGeometry(
                calibration_id=geometry.calibration_id,
                channel_map_id=geometry.channel_map_id,
                mics=mics,
                verified=False,
                notes="由接口契约版几何构造（未标记已实测核对）",
            )

        if real.mic_count < 2:
            raise ValueError(f"至少需要 2 个麦克风：{real.mic_count}")

        self._geometry = real
        self._contract = GeometryContract(
            calibration_id=real.calibration_id,
            positions=tuple(m.as_tuple() for m in real.mics),
            channel_map_id=real.channel_map_id,
        )
        self._sample_rate_hz = sample_rate_hz
        self._max_lag = max_lag_from_geometry(real.max_separation_m, sample_rate_hz)

    @property
    def geometry(self) -> ArrayGeometry | None:
        return self._geometry

    @property
    def diagnostics(self) -> DoaDiagnostics:
        return self._diagnostics

    @property
    def last_result(self) -> DoaResult | None:
        return self._last_result

    # ---- 估计 ----

    def estimate(self, audio_buffer, mono_ns: int) -> DoaResult:
        """对一帧多通道样本估计方向。

        ``audio_buffer`` 形状 (sample, channel)，通道顺序与几何一致
        （第 i 列对应几何里 channel_index = i+1 的麦克风）。
        """
        if self._geometry is None or self._sample_rate_hz <= 0:
            raise ValueError("必须先调用 configure() 绑定几何与采样率")

        data = np.asarray(audio_buffer, dtype=np.float64)
        if data.ndim == 1:
            data = data.reshape(-1, 1)
        if data.ndim != 2:
            raise ValueError(f"音频缓冲必须是二维 (sample, channel)：{data.shape}")

        geometry = self._geometry
        if data.shape[1] != geometry.mic_count:
            return self._unknown(
                mono_ns,
                f"通道数不匹配：音频 {data.shape[1]} 路，几何 {geometry.mic_count} 路",
            )

        if data.shape[0] < self._frame_samples:
            # 不足一帧：至少做一次短帧估计（帧长下限 64）
            frame_len = max(64, data.shape[0])
        else:
            frame_len = self._frame_samples

        # 逐帧处理，取可靠性最高的一帧作为该块结果
        best: DoaResult | None = None
        hop = max(1, int(frame_len * self._hop_ratio))
        start = 0
        while True:
            chunk = data[start : start + frame_len]
            if chunk.shape[0] < 64:
                break
            candidate = self._estimate_frame(chunk, mono_ns)
            if candidate.valid and (best is None or candidate.reliability > (best.reliability or 0)):
                best = candidate
            if start + frame_len >= data.shape[0]:
                break
            start += hop

        if best is None:
            reason = "无可用帧"
            diag = self._diagnostics
            if diag.frames_vad_rejected:
                reason = "全部帧未通过能量 VAD（静音）"
            elif diag.pairs_used == 0:
                reason = "没有通道对给出有效 TDOA"
            result = self._unknown(mono_ns, reason)
            self._last_result = result
            return result

        self._last_result = best
        return best

    # ---- 内部 ----

    def _unknown(self, mono_ns: int, reason: str) -> DoaResult:
        self._diagnostics.note(reason)
        return DoaResult(
            azimuth_deg=None,
            valid=False,
            coordinate_frame="array",
            algorithm=ALGORITHM_VERSION,
            reliability=None,
            mono_ns=mono_ns,
        )

    def _estimate_frame(self, frame: np.ndarray, mono_ns: int) -> DoaResult:
        self._diagnostics.frames_processed += 1

        active, dbfs = energy_vad(frame, self._vad_threshold_dbfs)
        if not active:
            self._diagnostics.frames_vad_rejected += 1
            return self._unknown(mono_ns, f"能量低于 VAD 门限（{dbfs:.1f} dBFS）")

        geometry = self._geometry
        assert geometry is not None
        positions = geometry.channel_positions()

        # 逐对 TDOA
        pair_rows: list[tuple[float, ...]] = []
        pair_reliabilities: list[float] = []
        all_pairs: list[tuple[int, int, float, float]] = []
        channel_indices = sorted(positions)
        for i_idx, i in enumerate(channel_indices):
            for j in channel_indices[i_idx + 1 :]:
                sig_i = frame[:, i - 1]
                sig_j = frame[:, j - 1]
                tdoa = gcc_phat(
                    sig_i,
                    sig_j,
                    self._sample_rate_hz,
                    max_lag_samples=self._max_lag,
                )
                if not tdoa.valid or tdoa.reliability < self._min_pair_reliability:
                    self._diagnostics.pairs_rejected += 1
                    self._diagnostics.note(
                        tdoa.reason or f"通道对可靠性不足（{tdoa.reliability:.2f}）"
                    )
                    continue
                self._diagnostics.pairs_used += 1
                pair_reliabilities.append(tdoa.reliability)
                all_pairs.append((i, j, tdoa.lag_samples, tdoa.reliability))
                pair_rows.append(self._build_equation(positions, i, j, tdoa.delay_s))

        if not pair_rows:
            return self._unknown(mono_ns, "没有通道对给出有效 TDOA")

        # 按几何形状选融合模型：
        # - 共线几何（线性阵）：沿阵列轴只有 1 个自由度，3D 最小二乘欠定，
        #   会把解拉向侧面。改用 1D 加权最小二乘解 sin(θ)。
        # - 非共线几何：3D 最小二乘解单位方向向量。
        axis = _collinear_axis(positions)
        if axis is not None:
            azimuth, residual, ok = self._solve_collinear(
                positions, all_pairs, axis, frame.shape[0]
            )
        else:
            direction, residual, ok = _solve_direction(pair_rows)
            azimuth = None
            if direction is not None:
                # 阵列坐标系：0° 正前（+z），向左（+y）为正
                azimuth = wrap180(math.degrees(math.atan2(direction[1], direction[2])))

        if not ok or azimuth is None:
            return self._unknown(mono_ns, "几何/时延不一致，无法解出方向")

        # 可靠性：各对可靠性的均值 × 解算残差惩罚
        mean_rel = sum(pair_reliabilities) / len(pair_reliabilities)
        penalty = math.exp(-residual * 4.0)
        reliability = float(max(0.0, min(1.0, mean_rel * penalty)))

        return DoaResult(
            azimuth_deg=wrap180(azimuth),
            valid=True,
            coordinate_frame="array",
            algorithm=ALGORITHM_VERSION,
            reliability=reliability,
            mono_ns=mono_ns,
        )

    def _solve_collinear(
        self,
        positions: dict[int, tuple[float, float, float]],
        pairs: list[tuple[int, int, float, float]],
        axis: tuple[float, float, float],
        frame_len: int,
    ) -> tuple[float | None, float, bool]:
        """共线阵列：加权最小二乘解 ``sin(θ)``。

        模型（远场平面波）：``τ_ij·c·fs = d_axis_ij · sin(θ)``，
        其中 ``d_axis_ij`` 是两麦沿阵列轴的有符号投影距离（米），
        ``τ_ij`` 为滞后采样点。

        注意：线性阵列只能确定 ``sin(θ)``，**无法区分前后**，
        因此输出范围是 ``[-90, 90]``，属物理固有的前后歧义。
        """
        ax, ay, az = axis
        rows: list[tuple[float, float, float]] = []
        for i, j, lag_samples, reliability in pairs:
            pi = positions[i]
            pj = positions[j]
            # 沿轴的有符号投影距离（取 p_j - p_i，与 lag_samples>0 表示 j 滞后一致）
            projection = (
                (pj[0] - pi[0]) * ax + (pj[1] - pi[1]) * ay + (pj[2] - pi[2]) * az
            )
            if abs(projection) < 1e-9:
                continue
            rhs = (lag_samples / self._sample_rate_hz) * SOUND_SPEED_MPS
            weight = max(reliability, 1e-3)
            rows.append((projection * weight, rhs * weight, weight))

        if not rows:
            return None, 0.0, False

        matrix = np.array([[r[0]] for r in rows], dtype=np.float64)
        rhs = np.array([r[1] for r in rows], dtype=np.float64)
        weights = np.array([r[2] for r in rows], dtype=np.float64)

        # 加权最小二乘
        weighted_matrix = matrix * weights[:, None]
        weighted_rhs = rhs * weights
        try:
            solution, *_ = np.linalg.lstsq(weighted_matrix, weighted_rhs, rcond=None)
        except np.linalg.LinAlgError:
            return None, 0.0, False

        sin_theta = float(solution[0])
        # sin 超界即物理不可达
        if abs(sin_theta) > 1.05:
            return None, 0.0, False
        sin_theta = float(np.clip(sin_theta, -1.0, 1.0))

        residual_vector = matrix @ solution - rhs
        residual = float(np.sqrt(np.mean(residual_vector**2)))
        if residual > SOUND_SPEED_MPS * 1e-3:
            return None, residual, False

        # 阵列轴若是 +y，则 sin(θ) 直接对应方位角；若为 -y 需反号
        if ay < 0:
            sin_theta = -sin_theta
        return math.degrees(math.asin(sin_theta)), residual, True

    def _build_equation(
        self,
        positions: dict[int, tuple[float, float, float]],
        i: int,
        j: int,
        delay_s: float,
    ) -> tuple[float, ...]:
        """构造 TDOA 线性方程行。

        模型：``τ_ij = (d_i - d_j) · u / c``，其中 ``u`` 是声源单位方向向量。

        设 ``p_i``、``p_j`` 为两麦位置（阵列系，z 正前、y 正左），则

        ``τ_ij = ((p_i - p_j) · u) / c``

        把未知量 ``u = (ux, uy, uz)`` 展开，方程为：

        ``(p_i.x - p_j.x)·ux + (p_i.y - p_j.y)·uy + (p_i.z - p_j.z)·uz = c·τ_ij``

        符号核对：``gcc_phat`` 的 ``lag_samples > 0`` 表示 **j 滞后 i**，
        即 ``τ_ij = t_j - t_i > 0``，其中 ``t_i = (p_i · u) / c``。
        因此 ``t_j - t_i = ((p_j - p_i) · u) / c``，上式中的位置差
        应取 ``p_j - p_i``（与此处一致）。
        """
        pi = positions[i]
        pj = positions[j]
        dx = pj[0] - pi[0]
        dy = pj[1] - pi[1]
        dz = pj[2] - pi[2]
        rhs = SOUND_SPEED_MPS * delay_s
        return (dx, dy, dz, rhs)


def _collinear_axis(
    positions: dict[int, tuple[float, float, float]],
) -> tuple[float, float, float] | None:
    """判断所有麦克风是否共线；是则返回单位阵列轴向量，否则 None。

    共线判据：把所有位置相对第一个点求差，检查这些差向量是否都平行于同一方向。
    容差 1 mm（麦克风阵列装配精度量级）。
    """
    if len(positions) < 2:
        return None
    indices = sorted(positions)
    origin = np.array(positions[indices[0]], dtype=np.float64)
    vecs = [np.array(positions[i], dtype=np.float64) - origin for i in indices[1:]]
    vecs = [v for v in vecs if np.linalg.norm(v) > 1e-9]
    if not vecs:
        return None

    # 取最长向量作为参考轴，减少数值误差
    reference = max(vecs, key=np.linalg.norm)
    axis = reference / np.linalg.norm(reference)
    for vec in vecs:
        length = np.linalg.norm(vec)
        # 垂直于 reference 的分量必须接近 0
        perpendicular = vec - np.dot(vec, axis) * axis
        if np.linalg.norm(perpendicular) > 1e-3:
            return None
        # 必须同向（否则是反向排列，仍属共线，用带符号投影已能处理）
        _ = length
    return (float(axis[0]), float(axis[1]), float(axis[2]))


def _solve_direction(
    rows: list[tuple[float, ...]],
) -> tuple[tuple[float, float, float] | None, float, bool]:
    """最小二乘解 ``A·u = b``，约束 ``|u| = 1``。

    做法：解无约束最小二乘得到 ``u0``，再归一化；若残差过大则判为不可信。

    返回 (单位方向向量 | None, 残差, 是否可接受)。
    """
    if len(rows) < 2:
        return None, 0.0, False
    matrix = np.array([row[:3] for row in rows], dtype=np.float64)
    rhs = np.array([row[3] for row in rows], dtype=np.float64)
    try:
        solution, *_ = np.linalg.lstsq(matrix, rhs, rcond=None)
    except np.linalg.LinAlgError:
        return None, 0.0, False
    norm = float(np.linalg.norm(solution))
    if norm < 1e-9:
        return None, 0.0, False
    unit = solution / norm
    residual_vector = matrix @ unit - rhs
    residual = float(np.sqrt(np.mean(residual_vector**2)))
    # 残差单位是米；超过声速×1ms 即认为几何与时延不自洽
    if residual > SOUND_SPEED_MPS * 1e-3:
        return tuple(float(v) for v in unit), residual, False
    return tuple(float(v) for v in unit), residual, True
