"""Legacy guardrail snapshots: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyGuardrailSnapshotStatus(StrEnum):
    """Where a legacy guardrail snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyGuardrailSnapshot:
    """A legacy guardrail snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    description: str
    model_id: str
    status: LegacyGuardrailSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailSnapshotStatus) -> bool:
        match self.status:
            case LegacyGuardrailSnapshotStatus.PROPOSED:
                match next_:
                    case LegacyGuardrailSnapshotStatus.APPROVED | LegacyGuardrailSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case LegacyGuardrailSnapshotStatus.APPROVED:
                return next_ == LegacyGuardrailSnapshotStatus.REJECTED
            case LegacyGuardrailSnapshotStatus.REJECTED:
                return next_ == LegacyGuardrailSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyGuardrailSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> LegacyGuardrailSnapshot:
        return LegacyGuardrailSnapshot(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            description=self.description,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_guardrail_snapshot(code: str, title: str) -> LegacyGuardrailSnapshot:
    """Starts a legacy guardrail snapshot in status proposed."""
    return LegacyGuardrailSnapshot(
        code=code,
        title=title,
        floor_value=0.0,
        description="",
        model_id="",
        status=LegacyGuardrailSnapshotStatus.PROPOSED,
    )


class LegacyGuardrailSnapshotStep(Protocol):
    """One step of the legacy guardrail snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float: ...


@dataclass
class RoundingLegacyGuardrailSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyGuardrailSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyGuardrailSnapshotFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentLegacyGuardrailSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleLegacyGuardrailSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLegacyGuardrailSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyGuardrailSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyGuardrailSnapshotEngine:
    """Runs the legacy guardrail snapshot steps in order and keeps a trace of each."""

    steps: list[LegacyGuardrailSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyGuardrailSnapshot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LegacyGuardrailSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_guardrail_snapshot_engine() -> LegacyGuardrailSnapshotEngine:
    return LegacyGuardrailSnapshotEngine(
        steps=[RoundingLegacyGuardrailSnapshotAdjuster(step=0.1), MinimumLegacyGuardrailSnapshotAdjuster(minimum=33.6), LegacyGuardrailSnapshotFloorValueOffsetAdjuster(weight=0.9), PercentLegacyGuardrailSnapshotAdjuster(percent=4.8), TitleLegacyGuardrailSnapshotAdjuster(factors={"west": 0.72, "south": 1.36, "central": 1.31}), CapLegacyGuardrailSnapshotAdjuster(cap=24405.0)],
        trace=[],
        floor=3.7,
        ceiling=33778.5,
    )


@dataclass
class LegacyGuardrailSnapshotView:
    """How screens and exports show a legacy guardrail snapshot."""

    code: str
    title: str
    floor_value: str
    description: str
    model_id: str
    status_label: str


def to_legacy_guardrail_snapshot_view(item: LegacyGuardrailSnapshot) -> LegacyGuardrailSnapshotView:
    return LegacyGuardrailSnapshotView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        description=item.description,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_guardrail_snapshot_views(items: list[LegacyGuardrailSnapshot]) -> list[LegacyGuardrailSnapshotView]:
    views: list[LegacyGuardrailSnapshotView] = []
    for item in items:
        views.append(to_legacy_guardrail_snapshot_view(item))
    return views


def sum_legacy_guardrail_snapshot_view(view: LegacyGuardrailSnapshotView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


def legacy_guardrail_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_guardrail_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21198.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21198.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_guardrail_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_guardrail_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-guardrail-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
