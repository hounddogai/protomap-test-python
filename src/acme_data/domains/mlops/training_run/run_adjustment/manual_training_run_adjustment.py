"""Manual training run adjustments: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualTrainingRunAdjustmentStatus(StrEnum):
    """Where a manual training run adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualTrainingRunAdjustment:
    """The record of a manual training run adjustment and its current status."""

    code: str
    title: str
    window_days: int
    notes: str
    bytes_scanned: int
    status: ManualTrainingRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTrainingRunAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualTrainingRunAdjustmentStatus) -> bool:
        match self.status:
            case ManualTrainingRunAdjustmentStatus.DRAFT:
                return next_ == ManualTrainingRunAdjustmentStatus.PENDING
            case ManualTrainingRunAdjustmentStatus.PENDING:
                return next_ == ManualTrainingRunAdjustmentStatus.SUSPENDED or next_ == ManualTrainingRunAdjustmentStatus.CLOSED
            case ManualTrainingRunAdjustmentStatus.ACTIVE:
                match next_:
                    case ManualTrainingRunAdjustmentStatus.CLOSED:
                        return True
                return False
            case ManualTrainingRunAdjustmentStatus.SUSPENDED:
                return next_ == ManualTrainingRunAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: ManualTrainingRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual training run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual training run adjustment'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.window_days), 2)

    def copy(self) -> ManualTrainingRunAdjustment:
        return ManualTrainingRunAdjustment(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_training_run_adjustment(code: str, title: str) -> ManualTrainingRunAdjustment:
    """Starts a manual training run adjustment in status draft."""
    return ManualTrainingRunAdjustment(
        code=code,
        title=title,
        window_days=0,
        notes="",
        bytes_scanned=0,
        status=ManualTrainingRunAdjustmentStatus.DRAFT,
    )


class ManualTrainingRunAdjustmentAdjuster(Protocol):
    """One step of the manual training run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTrainingRunAdjustment, value: float) -> float: ...


@dataclass
class TieredManualTrainingRunAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTrainingRunAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualTrainingRunAdjustmentWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ManualTrainingRunAdjustment, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingManualTrainingRunAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualTrainingRunAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualTrainingRunAdjustmentEngine:
    """Runs the manual training run adjustment steps in order and keeps a trace of each."""

    steps: list[ManualTrainingRunAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualTrainingRunAdjustment) -> float:
        current = item.net_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualTrainingRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_training_run_adjustment_engine() -> ManualTrainingRunAdjustmentEngine:
    return ManualTrainingRunAdjustmentEngine(
        steps=[TieredManualTrainingRunAdjustmentAdjuster(bounds=[1123.0, 5110.0, 9399.0], rates=[0.99, 0.98, 0.97]), ManualTrainingRunAdjustmentWindowDaysOffsetAdjuster(weight=0.49), RoundingManualTrainingRunAdjustmentAdjuster(step=0.05)],
        trace=[],
        floor=4.7,
        ceiling=79275.1,
    )


def merge_manual_training_run_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_training_run_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-training-run-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_training_run_adjustment_code(code: str) -> str:
    """Puts a manual training run adjustment code in its canonical MTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MTRA-"):
        return clean
    return f"MTRA-{clean.replace(' ', '-')}"


def manual_training_run_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
