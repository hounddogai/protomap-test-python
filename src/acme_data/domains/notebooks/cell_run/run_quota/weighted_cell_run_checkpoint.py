"""Weighted cell run checkpoints: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedCellRunCheckpointStatus(StrEnum):
    """Where a weighted cell run checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedCellRunCheckpoint:
    """One weighted cell run checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    tags: list[str]
    schema_version: int
    freshness_hours: int
    ceiling: float
    capacity: int
    duration_minutes: int
    limit: int
    status: WeightedCellRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunCheckpointStatus) -> bool:
        match self.status:
            case WeightedCellRunCheckpointStatus.NEW:
                match next_:
                    case WeightedCellRunCheckpointStatus.DONE | WeightedCellRunCheckpointStatus.FAILED:
                        return True
                return False
            case WeightedCellRunCheckpointStatus.QUEUED:
                match next_:
                    case WeightedCellRunCheckpointStatus.DONE:
                        return True
                return False
            case WeightedCellRunCheckpointStatus.RUNNING:
                match next_:
                    case WeightedCellRunCheckpointStatus.FAILED:
                        return True
                return False
            case WeightedCellRunCheckpointStatus.DONE:
                return next_ == WeightedCellRunCheckpointStatus.FAILED
        return False

    def move_to(self, next_: WeightedCellRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted cell run checkpoint'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.ceiling - float(self.limit), 2)

    def copy(self) -> WeightedCellRunCheckpoint:
        return WeightedCellRunCheckpoint(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            tags=self.tags,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_cell_run_checkpoint(code: str, title: str) -> WeightedCellRunCheckpoint:
    """Starts a weighted cell run checkpoint in status new."""
    return WeightedCellRunCheckpoint(
        code=code,
        title=title,
        job_id="",
        tags=[],
        schema_version=0,
        freshness_hours=0,
        ceiling=0.0,
        capacity=0,
        duration_minutes=0,
        limit=0,
        status=WeightedCellRunCheckpointStatus.NEW,
    )


class WeightedCellRunCheckpointRule(Protocol):
    """A rule a weighted cell run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunCheckpoint) -> list[str]: ...


@dataclass
class WeightedCellRunCheckpointTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WeightedCellRunCheckpoint) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WeightedCellRunCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunCheckpointCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCellRunCheckpoint) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunCheckpointAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedCellRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class WeightedCellRunCheckpointValidator:
    """Runs every rule of a weighted cell run checkpoint."""

    rules: list[WeightedCellRunCheckpointRule]

    def validate(self, item: WeightedCellRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCellRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_checkpoint_validator() -> WeightedCellRunCheckpointValidator:
    return WeightedCellRunCheckpointValidator(
        rules=[WeightedCellRunCheckpointTagsLimitRule(max_count=64, banned=["weighted"]), WeightedCellRunCheckpointTitleLengthRule(max_length=80), WeightedCellRunCheckpointCapacityRangeRule(min=120, max=1000), WeightedCellRunCheckpointAllowedTitleRule(allowed=["global"])],
    )


class WeightedCellRunCheckpointFactor(Protocol):
    """One step of the weighted cell run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float: ...


@dataclass
class CapWeightedCellRunCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleWeightedCellRunCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedCellRunCheckpointFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredWeightedCellRunCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedCellRunCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedCellRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedCellRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedCellRunCheckpointEngine:
    """Runs the weighted cell run checkpoint steps in order and keeps a trace of each."""

    steps: list[WeightedCellRunCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedCellRunCheckpoint) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCellRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_cell_run_checkpoint_engine() -> WeightedCellRunCheckpointEngine:
    return WeightedCellRunCheckpointEngine(
        steps=[CapWeightedCellRunCheckpointAdjuster(cap=26276.0), TitleWeightedCellRunCheckpointAdjuster(factors={"central": 1.09}), WeightedCellRunCheckpointFreshnessHoursOffsetAdjuster(weight=0.45), TieredWeightedCellRunCheckpointAdjuster(bounds=[3760.0, 4121.0, 4395.0], rates=[0.85, 1.16, 0.8]), RoundingWeightedCellRunCheckpointAdjuster(step=1.0), PercentWeightedCellRunCheckpointAdjuster(percent=0.8)],
        trace=[],
        floor=1.7,
        ceiling=74292.8,
    )


def weighted_cell_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_cell_run_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cell-run-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
