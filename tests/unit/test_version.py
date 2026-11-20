"""版本号管理测试：软件版本与事件协议版本必须分开。"""

import re

import echomeet
from echomeet.core.protocol import EVENT_SCHEMA_VERSION


def test_software_version_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", echomeet.__version__)


def test_protocol_version_distinct_from_software():
    assert EVENT_SCHEMA_VERSION != echomeet.__version__
    assert EVENT_SCHEMA_VERSION.startswith("1.0")


def test_p1_protocol_is_frozen():
    # P1 冻结正式 schema 后不得再带 draft 后缀；不兼容变更需升主版本
    assert not EVENT_SCHEMA_VERSION.endswith("-draft")