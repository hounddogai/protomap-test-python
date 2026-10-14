"""Batched topic baselines: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedTopicBaselineStatus(StrEnum):
    """Where a batched topic baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedTopicBaseline:
    """The record of a batched topic baseline and its current status."""

    code: str
    label: str
    tags: list[str]
    maximum: float
    weight: float
    description: str
    sample_rate: float
    source: str
    name: str
    version: int
    expires_at: int
    status: BatchedTopicBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTopicBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedTopicBaselineStatus) -> bool:
        match self.status:
            case BatchedTopicBaselineStatus.DRAFT:
                match next_:
                    case BatchedTopicBaselineStatus.PENDING | BatchedTopicBaselineStatus.CLOSED:
                        return True
                return False
            case BatchedTopicBaselineStatus.PENDING:
                match next_:
                    case BatchedTopicBaselineStatus.CLOSED:
                        return True
                return False
            case BatchedTopicBaselineStatus.ACTIVE:
                return next_ == BatchedTopicBaselineStatus.CLOSED
            case BatchedTopicBaselineStatus.SUSPENDED:
                return next_ == BatchedTopicBaselineStatus.CLOSED
        return False

    def move_to(self, next_: BatchedTopicBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched topic baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.version) + self.weight, 2)

    def copy(self) -> BatchedTopicBaseline:
        return BatchedTopicBaseline(
            code=self.code,
            label=self.label,
            tags=self.tags,
            maximum=self.maximum,
            weight=self.weight,
            description=self.description,
            sample_rate=self.sample_rate,
            source=self.source,
            name=self.name,
            version=self.version,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_topic_baseline(code: str, label: str) -> BatchedTopicBaseline:
    """Starts a batched topic baseline in status draft."""
    return BatchedTopicBaseline(
        code=code,
        label=label,
        tags=[],
        maximum=0.0,
        weight=0.0,
        description="",
        sample_rate=0.0,
        source="",
        name="",
        version=0,
        expires_at=0,
        status=BatchedTopicBaselineStatus.DRAFT,
    )


class BatchedTopicBaselineRule(Protocol):
    """A rule a batched topic baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTopicBaseline) -> list[str]: ...


@dataclass
class BatchedTopicBaselineCodeLengthRule:
    max_length: int

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTopicBaselineRequiredLabelRule:
    message: str

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicBaselineRequiredCodeRule:
    message: str

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicBaselineRequiredSourceRule:
    message: str

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTopicBaselineWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedTopicBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedTopicBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedTopicBaselineValidator:
    """Runs every rule of a batched topic baseline."""

    rules: list[BatchedTopicBaselineRule]

    def validate(self, item: BatchedTopicBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedTopicBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTopicBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_topic_baseline_validator() -> BatchedTopicBaselineValidator:
    return BatchedTopicBaselineValidator(
        rules=[BatchedTopicBaselineCodeLengthRule(max_length=120), BatchedTopicBaselineRequiredLabelRule(message="batched topic baseline needs an entry"), BatchedTopicBaselineRequiredCodeRule(message="batched topic baseline needs this field"), BatchedTopicBaselineRequiredSourceRule(message="batched topic baseline needs a value"), BatchedTopicBaselineWeightRangeRule(min=1.4, max=4149.6), BatchedTopicBaselineTagsLimitRule(max_count=32, banned=["batched", "tiered", "scheduled"])],
    )


class BatchedTopicBaselineAdjuster(Protocol):
    """One step of the batched topic baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTopicBaseline, value: float) -> float: ...


@dataclass
class FlaggedBatchedTopicBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedTopicBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceBatchedTopicBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: BatchedTopicBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedTopicBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedTopicBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedTopicBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedTopicBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedTopicBaselineEngine:
    """Runs the batched topic baseline steps in order and keeps a trace of each."""

    steps: list[BatchedTopicBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedTopicBaseline) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[BatchedTopicBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_topic_baseline_engine(flags: Registry) -> BatchedTopicBaselineEngine:
    return BatchedTopicBaselineEngine(
        steps=[FlaggedBatchedTopicBaselineAdjuster(flags=flags, flag="batched-topic-baseline-scheduled", percent=-9.4), SourceBatchedTopicBaselineAdjuster(factors={"north": 0.84}), RoundingBatchedTopicBaselineAdjuster(step=0.5), TieredBatchedTopicBaselineAdjuster(bounds=[3560.0, 7715.0], rates=[1.1, 0.85])],
        trace=[],
        floor=1.2,
        ceiling=61907.8,
    )


@dataclass
class BatchedTopicBaselineView:
    """How screens and exports show a batched topic baseline."""

    code_text: str
    label_text: str
    maximum: str
    weight: str
    description: str
    sample_rate: str
    source: str
    name: str
    version: str
    expires_at: str
    status_label: str


def to_batched_topic_baseline_view(item: BatchedTopicBaseline) -> BatchedTopicBaselineView:
    return BatchedTopicBaselineView(
        code_text=item.code,
        label_text=item.label,
        maximum=format(item.maximum, ".2f"),
        weight=format(item.weight, ".2f"),
        description=item.description,
        sample_rate=format(item.sample_rate, ".2f"),
        source=truncate(item.source, 40),
        name=item.name,
        version=str(item.version),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_topic_baseline_views(items: list[BatchedTopicBaseline]) -> list[BatchedTopicBaselineView]:
    views: list[BatchedTopicBaselineView] = []
    for item in items:
        views.append(to_batched_topic_baseline_view(item))
    return views


def sum_batched_topic_baseline_view(view: BatchedTopicBaselineView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_maximum + parsed_weight + parsed_sample_rate


def batched_topic_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_topic_baseline(score: float) -> str:
    """Names the band a batched topic baseline score falls in."""
    if score < 33.6:
        return "ok"
    if score < 93.8:
        return "critical"
    return "elevated"


def probe_batched_topic_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-topic-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
