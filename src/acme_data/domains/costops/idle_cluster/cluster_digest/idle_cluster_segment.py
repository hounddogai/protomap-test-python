"""Idle cluster segments: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.chargeback_forecast.tiered_chargeback_cycle import (
    TieredChargebackCycle,
    tiered_chargeback_cycle_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterSegmentStatus(StrEnum):
    """Where a idle cluster segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IdleClusterSegment:
    """A idle cluster segment. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    drift: float
    archived: bool
    status: IdleClusterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterSegmentStatus) -> bool:
        match self.status:
            case IdleClusterSegmentStatus.CREATED:
                return next_ == IdleClusterSegmentStatus.VALIDATED or next_ == IdleClusterSegmentStatus.RETIRED
            case IdleClusterSegmentStatus.VALIDATED:
                return next_ == IdleClusterSegmentStatus.PUBLISHED or next_ == IdleClusterSegmentStatus.RETIRED
            case IdleClusterSegmentStatus.PUBLISHED:
                return next_ == IdleClusterSegmentStatus.RETIRED
        return False

    def move_to(self, next_: IdleClusterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(float(self.attempts) + self.drift, 2)

    def copy(self) -> IdleClusterSegment:
        return IdleClusterSegment(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            drift=self.drift,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_segment(code: str, label: str) -> IdleClusterSegment:
    """Starts a idle cluster segment in status created."""
    return IdleClusterSegment(
        code=code,
        label=label,
        attempts=0,
        drift=0.0,
        archived=False,
        status=IdleClusterSegmentStatus.CREATED,
    )


class IdleClusterSegmentRule(Protocol):
    """A rule a idle cluster segment must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterSegment) -> list[str]: ...


@dataclass
class IdleClusterSegmentCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterSegmentRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterSegmentCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterSegmentValidator:
    """Runs every rule of a idle cluster segment."""

    rules: list[IdleClusterSegmentRule]

    def validate(self, item: IdleClusterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_segment_validator() -> IdleClusterSegmentValidator:
    return IdleClusterSegmentValidator(
        rules=[IdleClusterSegmentCodeLengthRule(max_length=1000), IdleClusterSegmentRequiredCodeRule(message="idle cluster segment needs a value"), IdleClusterSegmentCodePrefixRule(prefix="REF")],
    )


class IdleClusterSegmentAdjuster(Protocol):
    """One step of the idle cluster segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterSegment, value: float) -> float: ...


@dataclass
class CapIdleClusterSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelIdleClusterSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IdleClusterSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterSegmentAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: IdleClusterSegment, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredIdleClusterSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterSegmentEngine:
    """Runs the idle cluster segment steps in order and keeps a trace of each."""

    steps: list[IdleClusterSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterSegment) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_segment_engine() -> IdleClusterSegmentEngine:
    return IdleClusterSegmentEngine(
        steps=[CapIdleClusterSegmentAdjuster(cap=19380.0), LabelIdleClusterSegmentAdjuster(factors={"south": 0.89}), IdleClusterSegmentAttemptsOffsetAdjuster(weight=0.43), TieredIdleClusterSegmentAdjuster(bounds=[8359.0, 8427.0, 8491.0, 8635.0], rates=[1.18, 0.92, 0.88, 1.15])],
        trace=[],
        floor=0.6,
        ceiling=99523.7,
    )


@dataclass
class IdleClusterSegmentView:
    """How screens and exports show a idle cluster segment."""

    code: str
    label: str
    attempts: str
    drift_text: str
    archived: str
    status_label: str


def to_idle_cluster_segment_view(item: IdleClusterSegment) -> IdleClusterSegmentView:
    return IdleClusterSegmentView(
        code=item.code,
        label=item.label,
        attempts=str(item.attempts),
        drift_text=format(item.drift, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_segment_views(items: list[IdleClusterSegment]) -> list[IdleClusterSegmentView]:
    views: list[IdleClusterSegmentView] = []
    for item in items:
        views.append(to_idle_cluster_segment_view(item))
    return views


def sum_idle_cluster_segment_view(view: IdleClusterSegmentView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift_text)
    return float(parsed_attempts) + parsed_drift


def merge_idle_cluster_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_idle_cluster_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3789.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3789.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_chargeback_cycles_for_segment(items: list[TieredChargebackCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_idle_cluster_segments_from_cycle(items: list[TieredChargebackCycle]) -> list[IdleClusterSegment]:
    out: list[IdleClusterSegment] = []
    for item in items:
        derived = new_idle_cluster_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_idle_cluster_segment(item: IdleClusterSegment) -> float:
    return tiered_chargeback_cycle_weight(7, True)
