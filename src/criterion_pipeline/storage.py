"""Files written by a run: raw responses, rejects, flags and the manifest.

Layout (D-013), one immutable directory per run:

    <data_dir>/runs/<run_id>/raw/<pipeline>/<gas_day>/<cycle_id>-<CYC>_<direction>.<ext>
    <data_dir>/runs/<run_id>/rejects.csv | flags.csv | manifest.json | run.log
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from criterion_pipeline.model import FetchRequest, Flag, RawResponse, Reject, UnitResult

ISSUE_COLUMNS = (
    "run_id",
    "pipeline",
    "gas_day",
    "cycle",
    "direction",
    "source_file",
    "line_no",
    "reasons",
    "row_json",
)


def _json_default(value: Any) -> str:  # noqa: ANN401 - json hook
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


class RunDir:
    """Paths and writers for one run."""

    def __init__(self, data_dir: Path, run_id: str) -> None:
        self.data_dir = data_dir
        self.run_id = run_id
        self.root = data_dir / "runs" / run_id
        self.root.mkdir(parents=True, exist_ok=False)
        # Both files always exist, so "no rejects" is visible as a header-only file.
        for path in (self.rejects_path, self.flags_path):
            with path.open("w", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerow(ISSUE_COLUMNS)

    @property
    def rejects_path(self) -> Path:
        return self.root / "rejects.csv"

    @property
    def flags_path(self) -> Path:
        return self.root / "flags.csv"

    @property
    def log_path(self) -> Path:
        return self.root / "run.log"

    def relative(self, path: Path) -> str:
        """Path relative to data_dir with forward slashes: the value of flow_raw.file_name."""
        return path.relative_to(self.data_dir).as_posix()

    def raw_path(self, raw: RawResponse, ext: str) -> Path:
        req = raw.request
        name = f"{req.cycle.value}-{req.cycle.name}_{req.direction.label}.{ext}"
        return self.root / "raw" / req.pipeline / req.gas_day.isoformat() / name

    def write_raw(self, raw: RawResponse, ext: str) -> tuple[Path, str]:
        """Save the body exactly as received. Returns the path and its sha256."""
        path = self.raw_path(raw, ext)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(raw.body)
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written raw file
        return path, hashlib.sha256(raw.body).hexdigest()

    def _append(
        self, path: Path, request: FetchRequest, source_file: str, issues: list[Reject] | list[Flag]
    ) -> None:
        if not issues:
            return
        with path.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            for issue in issues:
                writer.writerow(
                    [
                        self.run_id,
                        request.pipeline,
                        request.gas_day.isoformat(),
                        request.cycle.name,
                        request.direction.label,
                        source_file,
                        issue.row.source.line_no,
                        "; ".join(issue.reasons),
                        json.dumps(issue.row.source.fields, default=_json_default, sort_keys=True),
                    ]
                )

    def append_rejects(
        self, request: FetchRequest, source_file: str, rejects: list[Reject]
    ) -> None:
        self._append(self.rejects_path, request, source_file, rejects)

    def append_flags(self, request: FetchRequest, source_file: str, flags: list[Flag]) -> None:
        self._append(self.flags_path, request, source_file, flags)

    def write_manifest(self, summary: dict[str, Any], results: list[UnitResult]) -> Path:
        units = [
            {
                "pipeline": r.request.pipeline,
                "gas_day": r.request.gas_day.isoformat(),
                "cycle": r.request.cycle.name,
                "direction": r.request.direction.label,
                "status": r.status.value,
                "raw_file": r.raw_file,
                "sha256": r.sha256,
                "url": r.url,
                "fetched_at": r.fetched_at.isoformat() if r.fetched_at else None,
                "rows_parsed": r.rows_parsed,
                "inserted": r.counts.inserted,
                "updated": r.counts.updated,
                "unchanged": r.counts.unchanged,
                "rejected": r.rejected,
                "flagged": r.flagged,
                "error": r.error,
            }
            for r in results
        ]
        path = self.root / "manifest.json"
        path.write_text(
            json.dumps({**summary, "units": units}, indent=2, default=_json_default) + "\n",
            encoding="utf-8",
        )
        return path
