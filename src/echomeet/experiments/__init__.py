"""科研实验记录与评测（P6/G5）。

模块划分：

- :mod:`echomeet.experiments.manifest` —— manifest 与文件 SHA-256 完整性
- :mod:`echomeet.experiments.recorder` —— 授权门控的录制器
- :mod:`echomeet.experiments.index_db` —— SQLite 目录索引
- :mod:`echomeet.experiments.evaluation` —— DOA 评测（区分真值/未标注）

目录合同（需求 4.3）：
    experiments/<experiment_id>/
        manifest.json
        raw/      # 原始 WAV/MP4/IMU CSV，录制完成后只读保护，禁止覆盖
        derived/  # 算法结果、校正轨迹、图表
        labels/   # 人工标注/基准真值
        reports/  # 实验结论与验收报告
"""

from echomeet.experiments.evaluation import (
    DoaEvaluation,
    EvaluationRow,
    evaluate_doa,
    format_evaluation_report,
    write_evaluation_csv,
)
from echomeet.experiments.index_db import ExperimentIndex, IndexEntry
from echomeet.experiments.manifest import (
    ExperimentManifest,
    FileEntry,
    GroundTruthInfo,
    new_manifest,
    sha256_file,
)
from echomeet.experiments.recorder import ExperimentRecorder, RecordingState
from echomeet.experiments.repository import (
    ExperimentError,
    ExperimentRepository,
    ManifestInfo,
    PlaybackController,
    StubExperimentRepository,
)

EXPERIMENT_SUBDIRS = ("raw", "derived", "labels", "reports")
"""单个实验目录的标准子目录。raw 与 derived 必须分离，原始文件不可被处理脚本覆盖。"""

__all__ = [
    "EXPERIMENT_SUBDIRS",
    "DoaEvaluation",
    "EvaluationRow",
    "ExperimentError",
    "ExperimentIndex",
    "ExperimentManifest",
    "ExperimentRecorder",
    "ExperimentRepository",
    "FileEntry",
    "GroundTruthInfo",
    "IndexEntry",
    "ManifestInfo",
    "PlaybackController",
    "RecordingState",
    "StubExperimentRepository",
    "evaluate_doa",
    "format_evaluation_report",
    "new_manifest",
    "sha256_file",
    "write_evaluation_csv",
]
