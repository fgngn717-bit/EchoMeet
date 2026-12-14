"""统一配置：TOML 读取 + dataclass 校验。

- 默认配置位于工程根 ``configs/default.toml``。
- 仓库内禁止存放密钥/口令；本地私有配置使用 ``configs/local*.toml``（不入库）。
- 所有取值在加载时校验，非法配置抛出 ConfigError（中文说明）。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError

_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


def default_project_root() -> Path:
    """src layout 下的工程根目录（src/echomeet/core/settings.py 向上 3 级）。"""
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class AudioSettings:
    preferred_name_pattern: str = "XVF3800"
    sample_rate_hz: int = 16000
    channels: int = 6
    raw_channels: tuple[int, ...] = (3, 4, 5, 6)
    geometry_path: str = ""


@dataclass(frozen=True)
class ImuSettings:
    port: str = ""
    baudrate: int = 115200


@dataclass(frozen=True)
class CameraSettings:
    index: int = 0


@dataclass(frozen=True)
class LoggingSettings:
    level: str = "INFO"
    directory: str = "logs"


@dataclass(frozen=True)
class UiSettings:
    hud_refresh_hz: int = 30


@dataclass(frozen=True)
class Settings:
    """应用统一配置快照（不可变）。"""

    project_root: Path
    audio: AudioSettings = AudioSettings()
    imu: ImuSettings = ImuSettings()
    camera: CameraSettings = CameraSettings()
    logging: LoggingSettings = LoggingSettings()
    ui: UiSettings = UiSettings()

    @property
    def log_dir(self) -> Path:
        p = Path(self.logging.directory)
        return p if p.is_absolute() else self.project_root / p

    @classmethod
    def load(
        cls,
        config_path: Path | str | None = None,
        project_root: Path | str | None = None,
    ) -> "Settings":
        """加载配置。config_path 为 None 时使用 ``<root>/configs/default.toml``。

        默认配置文件缺失时回退到内置默认值（保证无配置也能启动）；
        显式指定的配置文件缺失则报错。
        """
        root = Path(project_root).resolve() if project_root else default_project_root()
        explicit = config_path is not None
        path = Path(config_path) if explicit else root / "configs" / "default.toml"

        data: dict = {}
        if path.exists():
            try:
                with path.open("rb") as f:
                    data = tomllib.load(f)
            except tomllib.TOMLDecodeError as exc:
                raise ConfigError(f"配置文件不是合法 TOML：{path}（{exc}）") from exc
        elif explicit:
            raise ConfigError(f"指定的配置文件不存在：{path}")

        if not isinstance(data, dict):
            raise ConfigError(f"配置文件顶层必须是表（table）：{path}")

        devices = _section(data, "devices", path)
        audio = _audio(_section(devices, "audio", path), path)
        imu = _imu(_section(devices, "imu", path), path)
        camera = _camera(_section(devices, "camera", path), path)
        logging_ = _logging(_section(data, "logging", path), path)
        ui = _ui(_section(data, "ui", path), path)
        return cls(
            project_root=root,
            audio=audio,
            imu=imu,
            camera=camera,
            logging=logging_,
            ui=ui,
        )


def _section(data: dict, key: str, path: Path) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"配置节 [{key}] 必须是表：{path}")
    return value


def _get_int(section: dict, key: str, default: int, path: Path, minimum: int, maximum: int) -> int:
    value = section.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"配置项 {key} 必须是整数：{path}")
    if not minimum <= value <= maximum:
        raise ConfigError(f"配置项 {key} 超出范围 [{minimum}, {maximum}]：{value}（{path}）")
    return value


def _get_str(section: dict, key: str, default: str, path: Path) -> str:
    value = section.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"配置项 {key} 必须是字符串：{path}")
    return value


def _audio(s: dict, path: Path) -> AudioSettings:
    channels = _get_int(s, "channels", 6, path, 1, 64)
    raw = s.get("raw_channels", list(range(3, 7)) if channels == 6 else list(range(1, channels + 1)))
    if (not isinstance(raw, (list, tuple)) or len(raw) < 1
        or any(type(i) is not int or not 1 <= i <= channels for i in raw)
        or len(set(raw)) != len(raw)):
        raise ConfigError("raw_channels 必须为不重复且在采集范围内的 1 基通道号")
    return AudioSettings(
        preferred_name_pattern=_get_str(s, "preferred_name_pattern", "XVF3800", path),
        sample_rate_hz=_get_int(s, "sample_rate_hz", 16000, path, 1, 384000),
        channels=channels,
        raw_channels=tuple(raw),
        geometry_path=_get_str(s, "geometry_path", "", path),
    )


def _imu(s: dict, path: Path) -> ImuSettings:
    return ImuSettings(
        port=_get_str(s, "port", "", path),
        baudrate=_get_int(s, "baudrate", 115200, path, 1, 4_000_000),
    )


def _camera(s: dict, path: Path) -> CameraSettings:
    return CameraSettings(index=_get_int(s, "index", 0, path, 0, 64))


def _logging(s: dict, path: Path) -> LoggingSettings:
    level = _get_str(s, "level", "INFO", path).upper()
    if level not in _VALID_LOG_LEVELS:
        raise ConfigError(f"配置项 logging.level 非法：{level}（{path}）")
    directory = _get_str(s, "directory", "logs", path)
    if not directory.strip():
        raise ConfigError(f"配置项 logging.directory 不能为空：{path}")
    return LoggingSettings(level=level, directory=directory)


def _ui(s: dict, path: Path) -> UiSettings:
    return UiSettings(hud_refresh_hz=_get_int(s, "hud_refresh_hz", 30, path, 1, 120))
