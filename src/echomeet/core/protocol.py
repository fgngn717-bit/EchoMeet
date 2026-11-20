"""事件协议版本常量（P0 预留）。

软件版本号（echomeet.__version__）与事件协议版本号必须分开演进。
正式 EventEnvelope schema 与校验在 P1 实现并冻结；本阶段只保留版本标识，
不提供任何事件数据结构，避免下游误以为协议已实装。
"""

EVENT_SCHEMA_VERSION = "1.0-draft"
"""事件协议草案版本。P1 冻结后去掉 -draft 后缀并补充 JSON schema。"""