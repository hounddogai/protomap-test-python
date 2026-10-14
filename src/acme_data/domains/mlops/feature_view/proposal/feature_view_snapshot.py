"""Feature view snapshots: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FeatureViewSnapshotStatus(StrEnum):
    """Where a feature view snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FeatureViewSnapshot:
    """One feature view snapshot, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    phone: str
    null_ratio: float
    weight: float
    threshold: float
    budget: float
    margin: float
    attempts: int
    column: str
    status: FeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewSnapshotStatus) -> bool:
        match self.status:
            case FeatureViewSnapshotStatus.IDLE:
                match next_:
                    case FeatureViewSnapshotStatus.WARMING | FeatureViewSnapshotStatus.STOPPED:
                        return True
                return False
            case FeatureViewSnapshotStatus.WARMING:
                return next_ == FeatureViewSnapshotStatus.DRAINING or next_ == FeatureViewSnapshotStatus.STOPPED
            case FeatureViewSnapshotStatus.READY:
                return next_ == FeatureViewSnapshotStatus.DRAINING
            case FeatureViewSnapshotStatus.DRAINING:
                match next_:
                    case FeatureViewSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.budget - self.threshold, 2)

    def copy(self) -> FeatureViewSnapshot:
        return FeatureViewSnapshot(
            code=self.code,
            name=self.name,
            active=self.active,
            phone=self.phone,
            null_ratio=self.null_ratio,
            weight=self.weight,
            threshold=self.threshold,
            budget=self.budget,
            margin=self.margin,
            attempts=self.attempts,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_snapshot(code: str, name: str) -> FeatureViewSnapshot:
    """Starts a feature view snapshot in status idle."""
    return FeatureViewSnapshot(
        code=code,
        name=name,
        active=False,
        phone="",
        null_ratio=0.0,
        weight=0.0,
        threshold=0.0,
        budget=0.0,
        margin=0.0,
        attempts=0,
        column="",
        status=FeatureViewSnapshotStatus.IDLE,
    )


class FeatureViewSnapshotRule(Protocol):
    """A rule a feature view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewSnapshot) -> list[str]: ...


@dataclass
class FeatureViewSnapshotWeightRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewSnapshot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewSnapshotColumnLengthRule:
    max_length: int

    def check(self, item: FeatureViewSnapshot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewSnapshotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewSnapshot) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewSnapshotValidator:
    """Runs every rule of a feature view snapshot."""

    rules: list[FeatureViewSnapshotRule]

    def validate(self, item: FeatureViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_snapshot_validator() -> FeatureViewSnapshotValidator:
    return FeatureViewSnapshotValidator(
        rules=[FeatureViewSnapshotWeightRangeRule(min=0.2, max=1059.2), FeatureViewSnapshotCodePrefixRule(prefix="Q"), FeatureViewSnapshotColumnLengthRule(max_length=80), FeatureViewSnapshotBudgetRangeRule(min=2.4, max=3059.2)],
    )


class FeatureViewSnapshotStep(Protocol):
    """One step of the feature view snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewSnapshot, value: float) -> float: ...


@dataclass
class PercentFeatureViewSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFeatureViewSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFeatureViewSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FeatureViewSnapshotEngine:
    """Runs the feature view snapshot steps in order and keeps a trace of each."""

    steps: list[FeatureViewSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FeatureViewSnapshot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_feature_view_snapshot_engine(flags: Registry) -> FeatureViewSnapshotEngine:
    return FeatureViewSnapshotEngine(
        steps=[PercentFeatureViewSnapshotAdjuster(percent=7.2), FlaggedFeatureViewSnapshotAdjuster(flags=flags, flag="feature-view-snapshot-scheduled", percent=-6.3), TieredFeatureViewSnapshotAdjuster(bounds=[2549.0, 3904.0, 4790.0, 8421.0], rates=[0.99, 0.95, 0.85, 1.11]), RoundingFeatureViewSnapshotAdjuster(step=0.5)],
        trace=[],
        floor=1.0,
        ceiling=66019.3,
    )


def feature_view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8993.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8993.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_feature_view_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_feature_view_snapshot(score: float) -> str:
    """Names the band a feature view snapshot score falls in."""
    if score < 15.7:
        return "medium"
    if score < 61.9:
        return "minimal"
    if score < 69.2:
        return "ok"
    if score < 84.0:
        return "critical"
    return "high"
