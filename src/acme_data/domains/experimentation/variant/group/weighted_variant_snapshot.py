"""Weighted variant snapshots: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.snapshot.global_exposure_baseline import (
    global_exposure_baseline_bucket,
)
from acme_data.domains.experimentation.exposure.snapshot.scheduled_exposure_snapshot import (
    ScheduledExposureSnapshot,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedVariantSnapshotStatus(StrEnum):
    """Where a weighted variant snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedVariantSnapshot:
    """The record of a weighted variant snapshot and its current status."""

    code: str
    label: str
    sample_rate: float
    sequence: int
    channel: str
    segment: str
    revision: int
    priority: int
    attempts: int
    status: WeightedVariantSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedVariantSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedVariantSnapshotStatus) -> bool:
        match self.status:
            case WeightedVariantSnapshotStatus.NEW:
                return next_ == WeightedVariantSnapshotStatus.QUEUED
            case WeightedVariantSnapshotStatus.QUEUED:
                match next_:
                    case WeightedVariantSnapshotStatus.DONE:
                        return True
                return False
            case WeightedVariantSnapshotStatus.RUNNING:
                match next_:
                    case WeightedVariantSnapshotStatus.DONE | WeightedVariantSnapshotStatus.FAILED:
                        return True
                return False
            case WeightedVariantSnapshotStatus.DONE:
                match next_:
                    case WeightedVariantSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedVariantSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted variant snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'weighted variant snapshot'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.sequence) - self.sample_rate, 2)

    def copy(self) -> WeightedVariantSnapshot:
        return WeightedVariantSnapshot(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            channel=self.channel,
            segment=self.segment,
            revision=self.revision,
            priority=self.priority,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_variant_snapshot(code: str, label: str) -> WeightedVariantSnapshot:
    """Starts a weighted variant snapshot in status new."""
    return WeightedVariantSnapshot(
        code=code,
        label=label,
        sample_rate=0.0,
        sequence=0,
        channel="",
        segment="",
        revision=0,
        priority=0,
        attempts=0,
        status=WeightedVariantSnapshotStatus.NEW,
    )


class WeightedVariantSnapshotRule(Protocol):
    """A rule a weighted variant snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedVariantSnapshot) -> list[str]: ...


@dataclass
class WeightedVariantSnapshotAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is above maximum"]
        return []


@dataclass
class WeightedVariantSnapshotRequiredLabelRule:
    message: str

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedVariantSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantSnapshotRequiredCodeRule:
    message: str

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedVariantSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: WeightedVariantSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedVariantSnapshotValidator:
    """Runs every rule of a weighted variant snapshot."""

    rules: list[WeightedVariantSnapshotRule]

    def validate(self, item: WeightedVariantSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedVariantSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedVariantSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_variant_snapshot_validator() -> WeightedVariantSnapshotValidator:
    return WeightedVariantSnapshotValidator(
        rules=[WeightedVariantSnapshotAllowedSegmentRule(allowed=["legacy", "regional", "capped"]), WeightedVariantSnapshotRequiredLabelRule(message="weighted variant snapshot needs a value"), WeightedVariantSnapshotCodePrefixRule(prefix="OPS"), WeightedVariantSnapshotCodeLengthRule(max_length=32), WeightedVariantSnapshotRequiredCodeRule(message="weighted variant snapshot needs an entry"), WeightedVariantSnapshotLabelLengthRule(max_length=86400)],
    )


class WeightedVariantSnapshotAdjuster(Protocol):
    """One step of the weighted variant snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedVariantSnapshot, value: float) -> float: ...


@dataclass
class RoundingWeightedVariantSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedVariantSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedVariantSnapshotAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WeightedVariantSnapshot, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class TieredWeightedVariantSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedVariantSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedVariantSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedVariantSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedVariantSnapshotEngine:
    """Runs the weighted variant snapshot steps in order and keeps a trace of each."""

    steps: list[WeightedVariantSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedVariantSnapshot) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[WeightedVariantSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_variant_snapshot_engine(flags: Registry) -> WeightedVariantSnapshotEngine:
    return WeightedVariantSnapshotEngine(
        steps=[RoundingWeightedVariantSnapshotAdjuster(step=0.5), WeightedVariantSnapshotAttemptsOffsetAdjuster(weight=1.4), TieredWeightedVariantSnapshotAdjuster(bounds=[2386.0, 9318.0], rates=[1.05, 1.01]), FlaggedWeightedVariantSnapshotAdjuster(flags=flags, flag="weighted-variant-snapshot-weighted", percent=-0.3)],
        trace=[],
        floor=0.3,
        ceiling=35579.1,
    )


@dataclass
class WeightedVariantSnapshotView:
    """How screens and exports show a weighted variant snapshot."""

    code: str
    label: str
    sample_rate: str
    sequence: str
    channel: str
    segment: str
    revision: str
    priority_text: str
    attempts: str
    status_label: str


def to_weighted_variant_snapshot_view(item: WeightedVariantSnapshot) -> WeightedVariantSnapshotView:
    return WeightedVariantSnapshotView(
        code=item.code,
        label=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        sequence=str(item.sequence),
        channel=truncate(item.channel, 40),
        segment=item.segment,
        revision=str(item.revision),
        priority_text=str(item.priority),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_variant_snapshot_views(items: list[WeightedVariantSnapshot]) -> list[WeightedVariantSnapshotView]:
    views: list[WeightedVariantSnapshotView] = []
    for item in items:
        views.append(to_weighted_variant_snapshot_view(item))
    return views


def sum_weighted_variant_snapshot_view(view: WeightedVariantSnapshotView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_sequence = int(view.sequence)
    parsed_revision = int(view.revision)
    return parsed_sample_rate + float(parsed_sequence) + float(parsed_revision)


def probe_weighted_variant_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-variant-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_variant_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def weighted_variant_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_variant_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_exposure_snapshots_for_snapshot(items: list[ScheduledExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_variant_snapshots_from_snapshot(
    items: list[ScheduledExposureSnapshot],
) -> list[WeightedVariantSnapshot]:
    out: list[WeightedVariantSnapshot] = []
    for item in items:
        derived = new_weighted_variant_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_weighted_variant_snapshot(item: WeightedVariantSnapshot) -> str:
    return global_exposure_baseline_bucket(item.weighted_exposure())
