"""Dimension estimates: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import (
    DimensionSlot,
    normalize_dimension_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionEstimateStatus(StrEnum):
    """Where a dimension estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionEstimate:
    """One dimension estimate, with what the planners need to act on it."""

    code: str
    label: str
    timezone: str
    watermark: int
    country: str
    contact_email: str
    status: DimensionEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionEstimateStatus) -> bool:
        match self.status:
            case DimensionEstimateStatus.REQUESTED:
                match next_:
                    case DimensionEstimateStatus.GRANTED | DimensionEstimateStatus.REVOKED:
                        return True
                return False
            case DimensionEstimateStatus.GRANTED:
                match next_:
                    case DimensionEstimateStatus.REVOKED:
                        return True
                return False
            case DimensionEstimateStatus.REVOKED:
                match next_:
                    case DimensionEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dimension estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> DimensionEstimate:
        return DimensionEstimate(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            watermark=self.watermark,
            country=self.country,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_dimension_estimate(code: str, label: str) -> DimensionEstimate:
    """Starts a dimension estimate in status requested."""
    return DimensionEstimate(
        code=code,
        label=label,
        timezone="",
        watermark=0,
        country="",
        contact_email="",
        status=DimensionEstimateStatus.REQUESTED,
    )


class DimensionEstimateRule(Protocol):
    """A rule a dimension estimate must pass. Check returns its problems, or none."""

    def check(self, item: DimensionEstimate) -> list[str]: ...


@dataclass
class DimensionEstimateCountryLengthRule:
    max_length: int

    def check(self, item: DimensionEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionEstimateCodePrefixRule:
    prefix: str

    def check(self, item: DimensionEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionEstimateLabelLengthRule:
    max_length: int

    def check(self, item: DimensionEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionEstimateAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: DimensionEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class DimensionEstimateValidator:
    """Runs every rule of a dimension estimate."""

    rules: list[DimensionEstimateRule]

    def validate(self, item: DimensionEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_estimate_validator() -> DimensionEstimateValidator:
    return DimensionEstimateValidator(
        rules=[DimensionEstimateCountryLengthRule(max_length=16), DimensionEstimateCodePrefixRule(prefix="REF"), DimensionEstimateLabelLengthRule(max_length=255), DimensionEstimateAllowedTimezoneRule(allowed=["strict"])],
    )


class DimensionEstimateFactor(Protocol):
    """One step of the dimension estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionEstimate, value: float) -> float: ...


@dataclass
class PercentDimensionEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDimensionEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDimensionEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDimensionEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDimensionEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionEstimateEngine:
    """Runs the dimension estimate steps in order and keeps a trace of each."""

    steps: list[DimensionEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionEstimate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DimensionEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_estimate_engine(flags: Registry) -> DimensionEstimateEngine:
    return DimensionEstimateEngine(
        steps=[PercentDimensionEstimateAdjuster(percent=3.5), CapDimensionEstimateAdjuster(cap=24238.0), MinimumDimensionEstimateAdjuster(minimum=47.9), FlaggedDimensionEstimateAdjuster(flags=flags, flag="dimension-estimate-scheduled", percent=-0.8), RoundingDimensionEstimateAdjuster(step=0.25)],
        trace=[],
        floor=1.3,
        ceiling=40395.0,
    )


@dataclass
class DimensionEstimateReport:
    """Totals of dimension estimates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_dimension_estimate_report(
    title: str,
    items: list[DimensionEstimate],
    clock: Clock,
) -> DimensionEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DimensionEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29085.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29085.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_dimension_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dimension_slots_for_estimate(items: list[DimensionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_dimension_estimates_from_slot(items: list[DimensionSlot]) -> list[DimensionEstimate]:
    out: list[DimensionEstimate] = []
    for item in items:
        derived = new_dimension_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_dimension_estimate(item: DimensionEstimate) -> str:
    return normalize_dimension_slot_code(item.code)
