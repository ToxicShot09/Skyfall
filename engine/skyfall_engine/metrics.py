"""Per-step timing, written as JSON lines.

Each step records wall-clock offsets (seconds from the step's start) for the
stages that make up its latency, so slow steps can be attributed to capture,
prefill, decoding or execution.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

STAGES = ("frame", "first_token", "action_parsed", "executed")


class StepTimer:
    def __init__(self, run_id: str, step: int):
        self.run_id, self.step = run_id, step
        self._t0 = time.perf_counter()
        self.marks: dict[str, float] = {}
        self.fields: dict = {}

    def mark(self, stage: str) -> None:
        self.marks.setdefault(stage, round(time.perf_counter() - self._t0, 4))

    def set(self, **fields) -> None:
        self.fields.update(fields)

    def record(self) -> dict:
        return {"run": self.run_id, "step": self.step, **self.marks, **self.fields}


class MetricsLog:
    """Append-only JSONL log, kept on this computer only.

    Holds timings plus what is needed to review a run afterwards: the task, a one-line
    description of each action (including text typed), the model's stated reasoning and
    its final answer. Never holds screenshots.
    """

    def __init__(self, path: Path | None):
        self.path = path
        self.records: list[dict] = []
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: dict) -> None:
        self.records.append(record)
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(record) + "\n")


def summarise(records: list[dict], key: str = "executed") -> dict:
    """p50 and p95 of one stage across steps."""
    values = sorted(r[key] for r in records if key in r)
    if not values:
        return {"n": 0}

    def pct(p: float) -> float:
        k = (len(values) - 1) * p
        lo, hi = int(k), min(int(k) + 1, len(values) - 1)
        return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 3)

    return {"n": len(values), "p50": pct(0.5), "p95": pct(0.95)}
