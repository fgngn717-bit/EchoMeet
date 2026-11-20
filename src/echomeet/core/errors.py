"""EchoMeet 统一异常体系。所有自定义异常继承 EchoMeetError。"""


class EchoMeetError(Exception):
    """所有项目异常的基类。"""


class ConfigError(EchoMeetError):
    """配置缺失、格式非法或取值越界。"""


class DeviceError(EchoMeetError):
    """设备探测/访问失败（P0 仅探测；采集异常在后续阶段扩展）。"""


class ProtocolVersionError(EchoMeetError):
    """事件协议版本不兼容（P1 正式启用）。"""


class ProtocolError(EchoMeetError):
    """事件数据合同校验失败（字段缺失/非法、坐标系无效、payload 类型不符等）。"""


class ExpiredEventError(ProtocolError):
    """事件在发布/分发时已超过有效期，必须被拒绝而不是继续传播。"""


class SessionError(EchoMeetError):
    """会话状态非法（如向已结束会话发布事件、重复结束会话）。"""


class SourceModeError(EchoMeetError):
    """数据源模式与会话模式不一致；禁止静默覆写事件来源模式。"""