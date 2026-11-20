"""EchoMeet 统一异常体系。所有自定义异常继承 EchoMeetError。"""


class EchoMeetError(Exception):
    """所有项目异常的基类。"""


class ConfigError(EchoMeetError):
    """配置缺失、格式非法或取值越界。"""


class DeviceError(EchoMeetError):
    """设备探测/访问失败（P0 仅探测；采集异常在后续阶段扩展）。"""


class ProtocolVersionError(EchoMeetError):
    """事件协议版本不兼容（P1 正式启用）。"""