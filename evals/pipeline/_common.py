from __future__ import annotations

import json
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path


def read_jsonl_files(paths: list[Path]) -> list[dict]:
    rows: list[dict] = []
    for path in paths:
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    return rows


def sample_tail(rows: list[dict], sample: int | None) -> list[dict]:
    if sample is None or sample <= 0 or len(rows) <= sample:
        return rows
    return rows[-sample:]


def dated_out_path(base: str, filename: str) -> Path:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    path = Path("logs") / "evals" / base / day / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, obj: dict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=True, indent=2)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=True) + "\n")
