"""Adaptive tag policy metrics: the record, its calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveTagPolicyMetricStatus(StrEnum):
    """Where a adaptive tag policy metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveTagPolicyMetric:
    """A adaptive tag policy metric as the tag policy team keeps it."""

    code: str
    name: str
    priority: int
    source: str
    ends_at: int
    description: str
    dataset_id: str
    timezone: str
    model_id: str
    tags: list[str]
    window_days: int
    status: AdaptiveTagPolicyMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTagPolicyMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTagPolicyMetricStatus) -> bool:
        match self.status:
            case AdaptiveTagPolicyMetricStatus.DRAFT:
                return next_ == AdaptiveTagPolicyMetricStatus.CLOSED
            case AdaptiveTagPolicyMetricStatus.PENDING:
                match next_:
                    case AdaptiveTagPolicyMetricStatus.SUSPENDED | AdaptiveTagPolicyMetricStatus.CLOSED:
                        return True
                return False
            case AdaptiveTagPolicyMetricStatus.ACTIVE:
                return next_ == AdaptiveTagPolicyMetricStatus.SUSPENDED or next_ == AdaptiveTagPolicyMetricStatus.CLOSED
            case AdaptiveTagPolicyMetricStatus.SUSPENDED:
                return next_ == AdaptiveTagPolicyMetricStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveTagPolicyMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive tag policy metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive tag policy metric'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.priority) + float(self.window_days), 2)

    def copy(self) -> AdaptiveTagPolicyMetric:
        return AdaptiveTagPolicyMetric(
            code=self.code,
            name=self.name,
            priority=self.priority,
            source=self.source,
            ends_at=self.ends_at,
            description=self.description,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            model_id=self.model_id,
            tags=self.tags,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_tag_policy_metric(code: str, name: str) -> AdaptiveTagPolicyMetric:
    """Starts a adaptive tag policy metric in status draft."""
    return AdaptiveTagPolicyMetric(
        code=code,
        name=name,
        priority=0,
        source="",
        ends_at=0,
        description="",
        dataset_id="",
        timezone="",
        model_id="",
        tags=[],
        window_days=0,
        status=AdaptiveTagPolicyMetricStatus.DRAFT,
    )


class AdaptiveTagPolicyMetricModifier(Protocol):
    """One step of the adaptive tag policy metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float: ...


@dataclass
class TieredAdaptiveTagPolicyMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveTagPolicyMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveTagPolicyMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceAdaptiveTagPolicyMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveTagPolicyMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveTagPolicyMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTagPolicyMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveTagPolicyMetricEngine:
    """Runs the adaptive tag policy metric steps in order and keeps a trace of each."""

    steps: list[AdaptiveTagPolicyMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveTagPolicyMetric) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveTagPolicyMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_tag_policy_metric_engine(flags: Registry) -> AdaptiveTagPolicyMetricEngine:
    return AdaptiveTagPolicyMetricEngine(
        steps=[TieredAdaptiveTagPolicyMetricAdjuster(bounds=[5080.0, 7457.0], rates=[0.93, 1.13]), MinimumAdaptiveTagPolicyMetricAdjuster(minimum=19.4), RoundingAdaptiveTagPolicyMetricAdjuster(step=0.25), SourceAdaptiveTagPolicyMetricAdjuster(factors={"east": 0.84, "central": 0.81}), FlaggedAdaptiveTagPolicyMetricAdjuster(flags=flags, flag="adaptive-tag-policy-metric-primary", percent=-7.8), PercentAdaptiveTagPolicyMetricAdjuster(percent=6.3)],
        trace=[],
        floor=2.9,
        ceiling=99207.7,
    )


def adaptive_tag_policy_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def adaptive_tag_policy_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
