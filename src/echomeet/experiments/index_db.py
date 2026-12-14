"""实验目录索引（P6/G5）：SQLite 单文件数据库。

用途：跨实验检索（按会话/时间/是否含真值筛选），并记录 manifest 自身的
SHA-256，便于事后校验目录与索引是否一致。

设计约束：
- 索引是**派生数据**：删掉 ``index.db`` 可由 ``experiments/`` 完全重建，
  因此绝不放不可再生的信息在这里；
- 写库用事务，``add`` 幂等（同一 experiment_id 覆盖写）。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from echomeet.experiments.manifest import ExperimentManifest, sha256_file

SCHEMA_VERSION = 1


@dataclass
class IndexEntry:
    """索引中的一条实验记录。"""

    experiment_id: str
    session_id: str
    created_utc: str
    path: str
    event_count: int
    duration_ms: int
    source_mode: str
    research_mode: bool
    recording_authorized: bool
    audio_persisted: bool
    ground_truth_labeled: bool
    manifest_sha256: str
    software_version: str

    @classmethod
    def from_manifest(
        cls, manifest: ExperimentManifest, root: Path, manifest_path: Path | None = None
    ) -> "IndexEntry":
        path = Path(manifest_path) if manifest_path else root / "manifest.json"
        manifest_hash = sha256_file(path) if path.exists() else ""
        return cls(
            experiment_id=manifest.experiment_id,
            session_id=manifest.session_id,
            created_utc=manifest.created_utc,
            path=str(root),
            event_count=manifest.event_count,
            duration_ms=manifest.duration_ms,
            source_mode=manifest.source_mode,
            research_mode=manifest.research_mode,
            recording_authorized=manifest.recording_authorized,
            audio_persisted=any(f.kind == "audio" for f in manifest.files),
            ground_truth_labeled=manifest.ground_truth.labeled,
            manifest_sha256=manifest_hash,
            software_version=manifest.software_version,
        )


class ExperimentIndex:
    """实验目录的 SQLite 索引。"""

    def __init__(self, db_path: Path | str) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS experiments (
                    experiment_id        TEXT PRIMARY KEY,
                    session_id           TEXT NOT NULL,
                    created_utc          TEXT NOT NULL,
                    path                 TEXT NOT NULL,
                    event_count          INTEGER NOT NULL DEFAULT 0,
                    duration_ms          INTEGER NOT NULL DEFAULT 0,
                    source_mode          TEXT NOT NULL DEFAULT '',
                    research_mode        INTEGER NOT NULL DEFAULT 0,
                    recording_authorized INTEGER NOT NULL DEFAULT 0,
                    audio_persisted      INTEGER NOT NULL DEFAULT 0,
                    ground_truth_labeled INTEGER NOT NULL DEFAULT 0,
                    manifest_sha256      TEXT NOT NULL DEFAULT '',
                    software_version     TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def add(self, entry: IndexEntry) -> None:
        """写入/覆盖一条实验记录（幂等）。"""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO experiments (
                    experiment_id, session_id, created_utc, path, event_count,
                    duration_ms, source_mode, research_mode, recording_authorized,
                    audio_persisted, ground_truth_labeled, manifest_sha256,
                    software_version
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    entry.experiment_id,
                    entry.session_id,
                    entry.created_utc,
                    entry.path,
                    entry.event_count,
                    entry.duration_ms,
                    entry.source_mode,
                    int(entry.research_mode),
                    int(entry.recording_authorized),
                    int(entry.audio_persisted),
                    int(entry.ground_truth_labeled),
                    entry.manifest_sha256,
                    entry.software_version,
                ),
            )

    def get(self, experiment_id: str) -> IndexEntry | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM experiments WHERE experiment_id = ?", (experiment_id,)
            ).fetchone()
        return self._row_to_entry(row) if row else None

    def list(
        self, *, session_id: str | None = None, only_ground_truth: bool = False
    ) -> list[IndexEntry]:
        query = "SELECT * FROM experiments"
        clauses: list[str] = []
        params: list[object] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if only_ground_truth:
            clauses.append("ground_truth_labeled = 1")
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_utc ASC, experiment_id ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def remove(self, experiment_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM experiments WHERE experiment_id = ?", (experiment_id,)
            )
            return cursor.rowcount > 0

    def count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM experiments").fetchone()[0])

    def export_json(self, path: Path | str) -> Path:
        """导出索引为 JSON（便于离线查阅/比对）。"""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        entries = [entry.__dict__ for entry in self.list()]
        path.write_text(
            json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return path

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> IndexEntry:
        return IndexEntry(
            experiment_id=row["experiment_id"],
            session_id=row["session_id"],
            created_utc=row["created_utc"],
            path=row["path"],
            event_count=row["event_count"],
            duration_ms=row["duration_ms"],
            source_mode=row["source_mode"],
            research_mode=bool(row["research_mode"]),
            recording_authorized=bool(row["recording_authorized"]),
            audio_persisted=bool(row["audio_persisted"]),
            ground_truth_labeled=bool(row["ground_truth_labeled"]),
            manifest_sha256=row["manifest_sha256"],
            software_version=row["software_version"],
        )
