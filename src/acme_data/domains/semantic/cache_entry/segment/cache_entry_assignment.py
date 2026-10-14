"""Cache entry assignments: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.checkpoint.measure_reservation import (
    MeasureReservation,
    measure_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryAssignmentStatus(StrEnum):
    """Where a cache entry assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CacheEntryAssignment:
    """The record of a cache entry assignment and its current status."""

    code: str
    title: str
    quantity: int
    checksum: str
    phone: str
    status: CacheEntryAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryAssignmentStatus) -> bool:
        match self.status:
            case CacheEntryAssignmentStatus.OPEN:
                match next_:
                    case CacheEntryAssignmentStatus.IN_REVIEW | CacheEntryAssignmentStatus.REOPENED:
                        return True
                return False
            case CacheEntryAssignmentStatus.IN_REVIEW:
                match next_:
                    case CacheEntryAssignmentStatus.RESOLVED | CacheEntryAssignmentStatus.REOPENED:
                        return True
                return False
            case CacheEntryAssignmentStatus.RESOLVED:
                match next_:
                    case CacheEntryAssignmentStatus.REOPENED | CacheEntryAssignmentStatus.ARCHIVED:
                        return True
                return False
            case CacheEntryAssignmentStatus.REOPENED:
                match next_:
                    case CacheEntryAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry assignment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> CacheEntryAssignment:
        return CacheEntryAssignment(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            checksum=self.checksum,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_assignment(code: str, title: str) -> CacheEntryAssignment:
    """Starts a cache entry assignment in status open."""
    return CacheEntryAssignment(
        code=code,
        title=title,
        quantity=0,
        checksum="",
        phone="",
        status=CacheEntryAssignmentStatus.OPEN,
    )


class CacheEntryAssignmentRule(Protocol):
    """A rule a cache entry assignment must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryAssignment) -> list[str]: ...


@dataclass
class CacheEntryAssignmentAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CacheEntryAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is too long"]
        return []


@dataclass
class CacheEntryAssignmentRequiredChecksumRule:
    message: str

    def check(self, item: CacheEntryAssignment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAssignmentRequiredPhoneRule:
    message: str

    def check(self, item: CacheEntryAssignment) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntryAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryAssignmentRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAssignmentValidator:
    """Runs every rule of a cache entry assignment."""

    rules: list[CacheEntryAssignmentRule]

    def validate(self, item: CacheEntryAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_assignment_validator() -> CacheEntryAssignmentValidator:
    return CacheEntryAssignmentValidator(
        rules=[CacheEntryAssignmentAllowedPhoneRule(allowed=["default", "adaptive"]), CacheEntryAssignmentRequiredChecksumRule(message="cache entry assignment needs this field"), CacheEntryAssignmentRequiredPhoneRule(message="cache entry assignment needs an entry"), CacheEntryAssignmentTitleLengthRule(max_length=255), CacheEntryAssignmentCodeLengthRule(max_length=255), CacheEntryAssignmentRequiredTitleRule(message="cache entry assignment needs an entry")],
    )


class CacheEntryAssignmentAdjuster(Protocol):
    """One step of the cache entry assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryAssignment, value: float) -> float: ...


@dataclass
class FlaggedCacheEntryAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCacheEntryAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntryAssignmentEngine:
    """Runs the cache entry assignment steps in order and keeps a trace of each."""

    steps: list[CacheEntryAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntryAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_assignment_engine(flags: Registry) -> CacheEntryAssignmentEngine:
    return CacheEntryAssignmentEngine(
        steps=[FlaggedCacheEntryAssignmentAdjuster(flags=flags, flag="cache-entry-assignment-global", percent=4.4), PercentCacheEntryAssignmentAdjuster(percent=-5.9), TieredCacheEntryAssignmentAdjuster(bounds=[2307.0, 7135.0, 8365.0], rates=[1.04, 1.12, 1.02])],
        trace=[],
        floor=1.7,
        ceiling=1960.6,
    )


@dataclass
class CacheEntryAssignmentReport:
    """Totals of cache entry assignments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_cache_entry_assignment_report(
    title: str,
    items: list[CacheEntryAssignment],
    clock: Clock,
) -> CacheEntryAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cache_entry_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_cache_entry_assignment(score: float) -> str:
    """Names the band a cache entry assignment score falls in."""
    if score < 46.7:
        return "low"
    if score < 49.6:
        return "minimal"
    return "high"


def summarize_measure_reservations_for_assignment(items: list[MeasureReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_cache_entry_assignments_from_reservation(items: list[MeasureReservation]) -> list[CacheEntryAssignment]:
    out: list[CacheEntryAssignment] = []
    for item in items:
        derived = new_cache_entry_assignment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_cache_entry_assignment(item: CacheEntryAssignment) -> str:
    return measure_reservation_bucket(item.measured_value())
