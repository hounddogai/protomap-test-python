"""Adaptive domain bundles: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.reservation.scheduled_classification_reservation import (
    ScheduledClassificationReservation,
    scheduled_classification_reservation_weight,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveDomainBundleStatus(StrEnum):
    """Where a adaptive domain bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveDomainBundle:
    """One adaptive domain bundle, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    score: float
    checksum: str
    cost: float
    category: str
    priority: int
    status: AdaptiveDomainBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainBundleStatus) -> bool:
        match self.status:
            case AdaptiveDomainBundleStatus.PLANNED:
                match next_:
                    case AdaptiveDomainBundleStatus.CANCELLED:
                        return True
                return False
            case AdaptiveDomainBundleStatus.SCHEDULED:
                match next_:
                    case AdaptiveDomainBundleStatus.IN_PROGRESS | AdaptiveDomainBundleStatus.CANCELLED:
                        return True
                return False
            case AdaptiveDomainBundleStatus.IN_PROGRESS:
                return next_ == AdaptiveDomainBundleStatus.COMPLETED
            case AdaptiveDomainBundleStatus.COMPLETED:
                return next_ == AdaptiveDomainBundleStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveDomainBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.priority) + self.cost, 2)

    def copy(self) -> AdaptiveDomainBundle:
        return AdaptiveDomainBundle(
            code=self.code,
            label=self.label,
            phone=self.phone,
            score=self.score,
            checksum=self.checksum,
            cost=self.cost,
            category=self.category,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_domain_bundle(code: str, label: str) -> AdaptiveDomainBundle:
    """Starts a adaptive domain bundle in status planned."""
    return AdaptiveDomainBundle(
        code=code,
        label=label,
        phone="",
        score=0.0,
        checksum="",
        cost=0.0,
        category="",
        priority=0,
        status=AdaptiveDomainBundleStatus.PLANNED,
    )


class AdaptiveDomainBundleRule(Protocol):
    """A rule a adaptive domain bundle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainBundle) -> list[str]: ...


@dataclass
class AdaptiveDomainBundleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainBundlePhoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainBundlePriorityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainBundleCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDomainBundleRequiredPhoneRule:
    message: str

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDomainBundleScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDomainBundle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainBundleValidator:
    """Runs every rule of a adaptive domain bundle."""

    rules: list[AdaptiveDomainBundleRule]

    def validate(self, item: AdaptiveDomainBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDomainBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_bundle_validator() -> AdaptiveDomainBundleValidator:
    return AdaptiveDomainBundleValidator(
        rules=[AdaptiveDomainBundleRequiredCodeRule(message="adaptive domain bundle needs this field"), AdaptiveDomainBundlePhoneLengthRule(max_length=86400), AdaptiveDomainBundlePriorityRangeRule(min=80, max=3600), AdaptiveDomainBundleCodePrefixRule(prefix="X"), AdaptiveDomainBundleRequiredPhoneRule(message="adaptive domain bundle needs an entry"), AdaptiveDomainBundleScoreRangeRule(min=5.1, max=2167.5)],
    )


class AdaptiveDomainBundleStep(Protocol):
    """One step of the adaptive domain bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainBundle, value: float) -> float: ...


@dataclass
class AdaptiveDomainBundlePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: AdaptiveDomainBundle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentAdaptiveDomainBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveDomainBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveDomainBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDomainBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveDomainBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveDomainBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveDomainBundleEngine:
    """Runs the adaptive domain bundle steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveDomainBundle) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[AdaptiveDomainBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_domain_bundle_engine() -> AdaptiveDomainBundleEngine:
    return AdaptiveDomainBundleEngine(
        steps=[AdaptiveDomainBundlePriorityOffsetAdjuster(weight=0.76), PercentAdaptiveDomainBundleAdjuster(percent=-24.7), CapAdaptiveDomainBundleAdjuster(cap=28657.0), TieredAdaptiveDomainBundleAdjuster(bounds=[1071.0, 7798.0], rates=[1.08, 0.95])],
        trace=[],
        floor=2.2,
        ceiling=12082.9,
    )


def probe_adaptive_domain_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-domain-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_domain_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_classification_reservations_for_bundle(
    items: list[ScheduledClassificationReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_domain_bundles_from_reservation(
    items: list[ScheduledClassificationReservation],
) -> list[AdaptiveDomainBundle]:
    out: list[AdaptiveDomainBundle] = []
    for item in items:
        derived = new_adaptive_domain_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_adaptive_domain_bundle(item: AdaptiveDomainBundle) -> float:
    return scheduled_classification_reservation_weight(1, True)
