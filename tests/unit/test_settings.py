"""统一配置加载与校验测试（无需硬件/Qt）。"""

from pathlib import Path

import pytest

from echomeet.core.errors import ConfigError
from echomeet.core.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_load_repo_default_config():
    settings = Settings.load(project_root=REPO_ROOT)
    assert settings.audio.preferred_name_pattern == "XVF3800"
    assert settings.audio.sample_rate_hz == 16000
    assert settings.audio.channels == 6
    assert settings.imu.baudrate == 115200
    assert settings.logging.level == "INFO"
    assert settings.ui.hud_refresh_hz == 30


def test_missing_default_config_falls_back(tmp_path):
    settings = Settings.load(project_root=tmp_path)
    assert settings.audio.channels == 6
    assert settings.logging.level == "INFO"


def test_explicit_missing_config_raises(tmp_path):
    with pytest.raises(ConfigError, match="不存在"):
        Settings.load(config_path=tmp_path / "nope.toml", project_root=tmp_path)


def test_invalid_toml_raises(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("not [ valid toml", encoding="utf-8")
    with pytest.raises(ConfigError, match="TOML"):
        Settings.load(config_path=bad, project_root=tmp_path)


def test_out_of_range_channels_raises(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text("[devices.audio]\nchannels = 999\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="channels"):
        Settings.load(config_path=cfg, project_root=tmp_path)


def test_invalid_log_level_raises(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[logging]\nlevel = "VERBOSE"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="level"):
        Settings.load(config_path=cfg, project_root=tmp_path)


def test_non_integer_value_raises(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[devices.imu]\nbaudrate = "fast"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="baudrate"):
        Settings.load(config_path=cfg, project_root=tmp_path)


def test_log_dir_relative_to_root(tmp_path):
    settings = Settings.load(project_root=tmp_path)
    assert settings.log_dir == tmp_path / "logs"


def test_settings_immutable(tmp_path):
    settings = Settings.load(project_root=tmp_path)
    with pytest.raises(AttributeError):
        settings.audio = None  # type: ignore[misc]