"""Pending steward records: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.rollup.certification_adjustment import CertificationAdjustment
from acme_data.domains.catalogops.certification.rollup.default_certification_bundle import (
    default_certification_bundle_weight,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingStewardRecordStatus(StrEnum):
    """Where a pending steward record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingStewardRecord:
    """One pending steward record, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    phone: str
    freshness_hours: int
    ends_at: int
    job_id: str
    null_ratio: float
    attributes: dict[str, str]
    quantity: int
    grace_days: int
    status: PendingStewardRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStewardRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingStewardRecordStatus) -> bool:
        match self.status:
            case PendingStewardRecordStatus.OPEN:
                match next_:
                    case PendingStewardRecordStatus.RESOLVED:
                        return True
                return False
            case PendingStewardRecordStatus.IN_REVIEW:
                match next_:
                    case PendingStewardRecordStatus.RESOLVED | PendingStewardRecordStatus.REOPENED:
                        return True
                return False
            case PendingStewardRecordStatus.RESOLVED:
                return next_ == PendingStewardRecordStatus.REOPENED or next_ == PendingStewardRecordStatus.ARCHIVED
            case PendingStewardRecordStatus.REOPENED:
                match next_:
                    case PendingStewardRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingStewardRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending steward record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.ends_at) * float(self.grace_days), 2)

    def copy(self) -> PendingStewardRecord:
        return PendingStewardRecord(
            code=self.code,
            title=self.title,
            budget=self.budget,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            quantity=self.quantity,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_steward_record(code: str, title: str) -> PendingStewardRecord:
    """Starts a pending steward record in status open."""
    return PendingStewardRecord(
        code=code,
        title=title,
        budget=0.0,
        phone="",
        freshness_hours=0,
        ends_at=0,
        job_id="",
        null_ratio=0.0,
        attributes={},
        quantity=0,
        grace_days=0,
        status=PendingStewardRecordStatus.OPEN,
    )


class PendingStewardRecordRule(Protocol):
    """A rule a pending steward record must pass. Check returns its problems, or none."""

    def check(self, item: PendingStewardRecord) -> list[str]: ...


@dataclass
class PendingStewardRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingStewardRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class PendingStewardRecordPhoneLengthRule:
    max_length: int

    def check(self, item: PendingStewardRecord) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStewardRecordAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: PendingStewardRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is blocked"]
        return []


@dataclass
class PendingStewardRecordFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PendingStewardRecord) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingStewardRecordNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingStewardRecord) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingStewardRecordRequiredPhoneRule:
    message: str

    def check(self, item: PendingStewardRecord) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStewardRecordValidator:
    """Runs every rule of a pending steward record."""

    rules: list[PendingStewardRecordRule]

    def validate(self, item: PendingStewardRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingStewardRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStewardRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_steward_record_validator() -> PendingStewardRecordValidator:
    return PendingStewardRecordValidator(
        rules=[PendingStewardRecordBudgetRangeRule(min=4.7, max=4205.4), PendingStewardRecordPhoneLengthRule(max_length=64), PendingStewardRecordAllowedJobIdRule(allowed=["primary"]), PendingStewardRecordFreshnessHoursRangeRule(min=32, max=255), PendingStewardRecordNullRatioRangeRule(min=5.2, max=3461.5), PendingStewardRecordRequiredPhoneRule(message="pending steward record needs this field")],
    )


class PendingStewardRecordFactor(Protocol):
    """One step of the pending steward record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStewardRecord, value: float) -> float: ...


@dataclass
class PendingStewardRecordBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumPendingStewardRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingStewardRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingStewardRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingStewardRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPendingStewardRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingStewardRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingStewardRecordEngine:
    """Runs the pending steward record steps in order and keeps a trace of each."""

    steps: list[PendingStewardRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingStewardRecord) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PendingStewardRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_steward_record_engine(flags: Registry) -> PendingStewardRecordEngine:
    return PendingStewardRecordEngine(
        steps=[PendingStewardRecordBudgetOffsetAdjuster(weight=0.54), MinimumPendingStewardRecordAdjuster(minimum=20.0), FlaggedPendingStewardRecordAdjuster(flags=flags, flag="pending-steward-record-legacy", percent=-6.0), TieredPendingStewardRecordAdjuster(bounds=[6138.0, 6770.0, 6780.0, 9100.0], rates=[1.02, 1.02, 1.18, 0.91]), RoundingPendingStewardRecordAdjuster(step=0.1), PercentPendingStewardRecordAdjuster(percent=21.3)],
        trace=[],
        floor=0.7,
        ceiling=99553.8,
    )


def pending_steward_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20984.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_steward_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def pending_steward_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_certification_adjustments_for_record(items: list[CertificationAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_steward_records_from_adjustment(
    items: list[CertificationAdjustment],
) -> list[PendingStewardRecord]:
    out: list[PendingStewardRecord] = []
    for item in items:
        derived = new_pending_steward_record(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_pending_steward_record(item: PendingStewardRecord) -> float:
    return default_certification_bundle_weight(6, True)
