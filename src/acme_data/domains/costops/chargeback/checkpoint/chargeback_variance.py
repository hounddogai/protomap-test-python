"""Chargeback variances: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.milestone.warehouse_credit_checkpoint import (
    WarehouseCreditCheckpoint,
    warehouse_credit_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackVarianceStatus(StrEnum):
    """Where a chargeback variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackVariance:
    """The record of a chargeback variance and its current status."""

    code: str
    label: str
    weight: float
    version: int
    archived: bool
    duration_minutes: int
    timezone: str
    status: ChargebackVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackVarianceStatus) -> bool:
        match self.status:
            case ChargebackVarianceStatus.REQUESTED:
                return next_ == ChargebackVarianceStatus.GRANTED
            case ChargebackVarianceStatus.GRANTED:
                return next_ == ChargebackVarianceStatus.EXPIRED
            case ChargebackVarianceStatus.REVOKED:
                match next_:
                    case ChargebackVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.version), 2)

    def copy(self) -> ChargebackVariance:
        return ChargebackVariance(
            code=self.code,
            label=self.label,
            weight=self.weight,
            version=self.version,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_variance(code: str, label: str) -> ChargebackVariance:
    """Starts a chargeback variance in status requested."""
    return ChargebackVariance(
        code=code,
        label=label,
        weight=0.0,
        version=0,
        archived=False,
        duration_minutes=0,
        timezone="",
        status=ChargebackVarianceStatus.REQUESTED,
    )


class ChargebackVarianceRule(Protocol):
    """A rule a chargeback variance must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackVariance) -> list[str]: ...


@dataclass
class ChargebackVarianceRequiredLabelRule:
    message: str

    def check(self, item: ChargebackVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackVarianceRequiredCodeRule:
    message: str

    def check(self, item: ChargebackVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackVarianceRequiredTimezoneRule:
    message: str

    def check(self, item: ChargebackVariance) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackVarianceArchivedGuardRule:
    limit: float

    def check(self, item: ChargebackVariance) -> list[str]:
        if item.archived and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while archived"]
        return []


@dataclass
class ChargebackVarianceValidator:
    """Runs every rule of a chargeback variance."""

    rules: list[ChargebackVarianceRule]

    def validate(self, item: ChargebackVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_variance_validator() -> ChargebackVarianceValidator:
    return ChargebackVarianceValidator(
        rules=[ChargebackVarianceRequiredLabelRule(message="chargeback variance needs a value"), ChargebackVarianceRequiredCodeRule(message="chargeback variance needs an entry"), ChargebackVarianceRequiredTimezoneRule(message="chargeback variance needs a value"), ChargebackVarianceArchivedGuardRule(limit=7.3)],
    )


class ChargebackVarianceModifier(Protocol):
    """One step of the chargeback variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackVariance, value: float) -> float: ...


@dataclass
class LabelChargebackVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedChargebackVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumChargebackVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackVarianceEngine:
    """Runs the chargeback variance steps in order and keeps a trace of each."""

    steps: list[ChargebackVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackVariance) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_variance_engine(flags: Registry) -> ChargebackVarianceEngine:
    return ChargebackVarianceEngine(
        steps=[LabelChargebackVarianceAdjuster(factors={"west": 0.78}), FlaggedChargebackVarianceAdjuster(flags=flags, flag="chargeback-variance-tiered", percent=8.3), TieredChargebackVarianceAdjuster(bounds=[988.0, 1689.0, 2717.0, 2864.0], rates=[1.18, 0.89, 0.8, 0.86]), MinimumChargebackVarianceAdjuster(minimum=8.4)],
        trace=[],
        floor=0.8,
        ceiling=68354.7,
    )


@dataclass
class ChargebackVarianceReport:
    """Totals of chargeback variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_chargeback_variance_report(
    title: str,
    items: list[ChargebackVariance],
    clock: Clock,
) -> ChargebackVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_chargeback_variance_code(code: str) -> str:
    """Puts a chargeback variance code in its canonical CV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CV-"):
        return clean
    return f"CV-{clean.replace(' ', '-')}"


def chargeback_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_chargeback_variance(score: float) -> str:
    """Names the band a chargeback variance score falls in."""
    if score < 50.1:
        return "low"
    if score < 56.8:
        return "minimal"
    if score < 70.9:
        return "watch"
    if score < 74.9:
        return "critical"
    return "high"


def merge_chargeback_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_warehouse_credit_checkpoints_for_variance(items: list[WarehouseCreditCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_chargeback_variances_from_checkpoint(items: list[WarehouseCreditCheckpoint]) -> list[ChargebackVariance]:
    out: list[ChargebackVariance] = []
    for item in items:
        derived = new_chargeback_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_chargeback_variance(item: ChargebackVariance) -> float:
    return warehouse_credit_checkpoint_weight(2, True)
