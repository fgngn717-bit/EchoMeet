"""事件协议版本常量。

软件版本号（echomeet.__version__）与事件协议版本号必须分开演进。
P1 已冻结 EventEnvelope schema 1.0（见 ``core/events.py`` 与
``schemas/event_envelope.schema.json``）；后续不兼容变更必须升主版本号。
"""

EVENT_SCHEMA_VERSION = "1.0"
"""事件协议版本。P1 冻结；不兼容变更需升主版本（2.0、3.0…）。"""
