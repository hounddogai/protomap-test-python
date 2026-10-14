"""Pending analysis thresholds: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.allocation.scheduled_exposure_record import (
    scheduled_exposure_record_bucket,
)
from acme_data.domains.experimentation.exposure.allocation.seasonal_exposure_override import (
    SeasonalExposureOverride,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PendingAnalysisThresholdStatus(StrEnum):
    """Where a pending analysis threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingAnalysisThreshold:
    """One pending analysis threshold, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    sample_rate: float
    label: str
    source: str
    starts_at: int
    status: PendingAnalysisThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisThresholdStatus) -> bool:
        match self.status:
            case PendingAnalysisThresholdStatus.IDLE:
                match next_:
                    case PendingAnalysisThresholdStatus.DRAINING:
                        return True
                return False
            case PendingAnalysisThresholdStatus.WARMING:
                match next_:
                    case PendingAnalysisThresholdStatus.DRAINING | PendingAnalysisThresholdStatus.STOPPED:
                        return True
                return False
            case PendingAnalysisThresholdStatus.READY:
                return next_ == PendingAnalysisThresholdStatus.DRAINING or next_ == PendingAnalysisThresholdStatus.STOPPED
            case PendingAnalysisThresholdStatus.DRAINING:
                match next_:
                    case PendingAnalysisThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAnalysisThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) * float(self.limit), 2)

    def copy(self) -> PendingAnalysisThreshold:
        return PendingAnalysisThreshold(
            code=self.code,
            name=self.name,
            limit=self.limit,
            sample_rate=self.sample_rate,
            label=self.label,
            source=self.source,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_analysis_threshold(code: str, name: str) -> PendingAnalysisThreshold:
    """Starts a pending analysis threshold in status idle."""
    return PendingAnalysisThreshold(
        code=code,
        name=name,
        limit=0,
        sample_rate=0.0,
        label="",
        source="",
        starts_at=0,
        status=PendingAnalysisThresholdStatus.IDLE,
    )


class PendingAnalysisThresholdRule(Protocol):
    """A rule a pending analysis threshold must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisThreshold) -> list[str]: ...


@dataclass
class PendingAnalysisThresholdCodePrefixRule:
    prefix: str

    def check(self, item: PendingAnalysisThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingAnalysisThresholdLimitRangeRule:
    min: int
    max: int

    def check(self, item: PendingAnalysisThreshold) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PendingAnalysisThresholdSourceLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisThreshold) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisThresholdValidator:
    """Runs every rule of a pending analysis threshold."""

    rules: list[PendingAnalysisThresholdRule]

    def validate(self, item: PendingAnalysisThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAnalysisThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_threshold_validator() -> PendingAnalysisThresholdValidator:
    return PendingAnalysisThresholdValidator(
        rules=[PendingAnalysisThresholdCodePrefixRule(prefix="REF"), PendingAnalysisThresholdLimitRangeRule(min=32, max=80), PendingAnalysisThresholdSourceLengthRule(max_length=16)],
    )


class PendingAnalysisThresholdFactor(Protocol):
    """One step of the pending analysis threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAnalysisThreshold, value: float) -> float: ...


@dataclass
class SourcePendingAnalysisThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PendingAnalysisThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingAnalysisThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAnalysisThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingAnalysisThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingAnalysisThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPendingAnalysisThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAnalysisThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingAnalysisThresholdEngine:
    """Runs the pending analysis threshold steps in order and keeps a trace of each."""

    steps: list[PendingAnalysisThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingAnalysisThreshold) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingAnalysisThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_analysis_threshold_engine() -> PendingAnalysisThresholdEngine:
    return PendingAnalysisThresholdEngine(
        steps=[SourcePendingAnalysisThresholdAdjuster(factors={"north": 0.79}), TieredPendingAnalysisThresholdAdjuster(bounds=[2060.0, 5472.0, 7669.0], rates=[0.93, 0.82, 0.92]), RoundingPendingAnalysisThresholdAdjuster(step=0.25), MinimumPendingAnalysisThresholdAdjuster(minimum=43.0)],
        trace=[],
        floor=3.1,
        ceiling=53762.8,
    )


def classify_pending_analysis_threshold(score: float) -> str:
    """Names the band a pending analysis threshold score falls in."""
    if score < 2.2:
        return "medium"
    if score < 82.5:
        return "low"
    return "minimal"


def pending_analysis_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_analysis_threshold_code(code: str) -> str:
    """Puts a pending analysis threshold code in its canonical PAT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAT-"):
        return clean
    return f"PAT-{clean.replace(' ', '-')}"


def merge_pending_analysis_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_seasonal_exposure_overrides_for_threshold(items: list[SeasonalExposureOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_pending_analysis_thresholds_from_override(
    items: list[SeasonalExposureOverride],
) -> list[PendingAnalysisThreshold]:
    out: list[PendingAnalysisThreshold] = []
    for item in items:
        derived = new_pending_analysis_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_pending_analysis_threshold(item: PendingAnalysisThreshold) -> str:
    return scheduled_exposure_record_bucket(item.adjusted_total())
