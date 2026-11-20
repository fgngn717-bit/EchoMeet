"""未来 AI 服务器 / 眼镜端接口合同（仅类型预留，V1.0 不实现）。

设计依据：需求 3.2。网络结果必须携带 event_id、track_id、采集时间、产出时间、
坐标系、置信度、有效期；断连时撤销服务器依赖内容并提示离线。
这些 Protocol 只描述边界，没有任何实现与网络依赖（不引入 FastAPI/WebSocket）。
"""

from __future__ import annotations

from typing import Mapping, Protocol


class RemoteHealthClient(Protocol):
    """AI 服务器基础健康检查（第 23 轮取消 GPU 调度，仅保留健康检查）。"""

    def health(self) -> Mapping[str, object]:
        """返回服务健康状态快照。"""
        ...


class GlassesLink(Protocol):
    """眼镜端链路合同（V3.0）。"""

    def send_hud_state(self, state: Mapping[str, object]) -> None:
        """向眼镜端推送带版本/时间戳/有效期的 HUD 状态。"""
        ...

    def is_connected(self) -> bool:
        """链路是否可用；断连时上层必须降级为本地能力。"""
        ...