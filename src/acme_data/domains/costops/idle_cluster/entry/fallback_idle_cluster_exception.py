"""Fallback idle cluster exceptions: the record, its calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.entry.legacy_budget_forecast import normalize_legacy_budget_forecast_code
from acme_data.domains.costops.budget.entry.primary_budget_milestone import PrimaryBudgetMilestone
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackIdleClusterExceptionStatus(StrEnum):
    """Where a fallback idle cluster exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackIdleClusterException:
    """The record of a fallback idle cluster exception and its current status."""

    code: str
    label: str
    score: float
    sample_rate: float
    summary: str
    attributes: dict[str, str]
    sequence: int
    column: str
    contact_email: str
    status: FallbackIdleClusterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIdleClusterExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackIdleClusterExceptionStatus) -> bool:
        match self.status:
            case FallbackIdleClusterExceptionStatus.IDLE:
                match next_:
                    case FallbackIdleClusterExceptionStatus.DRAINING | FallbackIdleClusterExceptionStatus.STOPPED:
                        return True
                return False
            case FallbackIdleClusterExceptionStatus.WARMING:
                match next_:
                    case FallbackIdleClusterExceptionStatus.DRAINING:
                        return True
                return False
            case FallbackIdleClusterExceptionStatus.READY:
                match next_:
                    case FallbackIdleClusterExceptionStatus.DRAINING:
                        return True
                return False
            case FallbackIdleClusterExceptionStatus.DRAINING:
                match next_:
                    case FallbackIdleClusterExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackIdleClusterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback idle cluster exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.score + self.sample_rate, 2)

    def copy(self) -> FallbackIdleClusterException:
        return FallbackIdleClusterException(
            code=self.code,
            label=self.label,
            score=self.score,
            sample_rate=self.sample_rate,
            summary=self.summary,
            attributes=self.attributes,
            sequence=self.sequence,
            column=self.column,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_idle_cluster_exception(code: str, label: str) -> FallbackIdleClusterException:
    """Starts a fallback idle cluster exception in status idle."""
    return FallbackIdleClusterException(
        code=code,
        label=label,
        score=0.0,
        sample_rate=0.0,
        summary="",
        attributes={},
        sequence=0,
        column="",
        contact_email="",
        status=FallbackIdleClusterExceptionStatus.IDLE,
    )


class FallbackIdleClusterExceptionAdjuster(Protocol):
    """One step of the fallback idle cluster exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackIdleClusterException, value: float) -> float: ...


@dataclass
class FallbackIdleClusterExceptionSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: FallbackIdleClusterException, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentFallbackIdleClusterExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackIdleClusterException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackIdleClusterExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackIdleClusterException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackIdleClusterExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackIdleClusterException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackIdleClusterExceptionEngine:
    """Runs the fallback idle cluster exception steps in order and keeps a trace of each."""

    steps: list[FallbackIdleClusterExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackIdleClusterException) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackIdleClusterException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_idle_cluster_exception_engine() -> FallbackIdleClusterExceptionEngine:
    return FallbackIdleClusterExceptionEngine(
        steps=[FallbackIdleClusterExceptionSampleRateOffsetAdjuster(weight=0.76), PercentFallbackIdleClusterExceptionAdjuster(percent=-9.4), MinimumFallbackIdleClusterExceptionAdjuster(minimum=39.9), CapFallbackIdleClusterExceptionAdjuster(cap=17164.0)],
        trace=[],
        floor=0.2,
        ceiling=74699.2,
    )


def probe_fallback_idle_cluster_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-idle-cluster-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_idle_cluster_exception(score: float) -> str:
    """Names the band a fallback idle cluster exception score falls in."""
    if score < 20.6:
        return "critical"
    if score < 51.9:
        return "elevated"
    if score < 60.5:
        return "high"
    return "watch"


def merge_fallback_idle_cluster_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_idle_cluster_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_primary_budget_milestones_for_exception(items: list[PrimaryBudgetMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_idle_cluster_exceptions_from_milestone(
    items: list[PrimaryBudgetMilestone],
) -> list[FallbackIdleClusterException]:
    out: list[FallbackIdleClusterException] = []
    for item in items:
        derived = new_fallback_idle_cluster_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_fallback_idle_cluster_exception(item: FallbackIdleClusterException) -> str:
    return normalize_legacy_budget_forecast_code(item.code)
