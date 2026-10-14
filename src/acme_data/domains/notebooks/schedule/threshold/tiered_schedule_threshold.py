"""Tiered schedule thresholds: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_rollup.default_schedule_digest import (
    normalize_default_schedule_digest_code,
)
from acme_data.domains.notebooks.schedule.schedule_rollup.rolling_schedule_budget import RollingScheduleBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredScheduleThresholdStatus(StrEnum):
    """Where a tiered schedule threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredScheduleThreshold:
    """A tiered schedule threshold. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    country: str
    segment: str
    status: TieredScheduleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleThresholdStatus) -> bool:
        match self.status:
            case TieredScheduleThresholdStatus.REQUESTED:
                return next_ == TieredScheduleThresholdStatus.GRANTED or next_ == TieredScheduleThresholdStatus.EXPIRED
            case TieredScheduleThresholdStatus.GRANTED:
                return next_ == TieredScheduleThresholdStatus.REVOKED
            case TieredScheduleThresholdStatus.REVOKED:
                match next_:
                    case TieredScheduleThresholdStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredScheduleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered schedule threshold'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> TieredScheduleThreshold:
        return TieredScheduleThreshold(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            country=self.country,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_schedule_threshold(code: str, name: str) -> TieredScheduleThreshold:
    """Starts a tiered schedule threshold in status requested."""
    return TieredScheduleThreshold(
        code=code,
        name=name,
        window_days=0,
        country="",
        segment="",
        status=TieredScheduleThresholdStatus.REQUESTED,
    )


class TieredScheduleThresholdRule(Protocol):
    """A rule a tiered schedule threshold must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleThreshold) -> list[str]: ...


@dataclass
class TieredScheduleThresholdRequiredNameRule:
    message: str

    def check(self, item: TieredScheduleThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleThresholdNameLengthRule:
    max_length: int

    def check(self, item: TieredScheduleThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleThresholdAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: TieredScheduleThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class TieredScheduleThresholdCountryLengthRule:
    max_length: int

    def check(self, item: TieredScheduleThreshold) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleThresholdCodeLengthRule:
    max_length: int

    def check(self, item: TieredScheduleThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleThresholdValidator:
    """Runs every rule of a tiered schedule threshold."""

    rules: list[TieredScheduleThresholdRule]

    def validate(self, item: TieredScheduleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredScheduleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_threshold_validator() -> TieredScheduleThresholdValidator:
    return TieredScheduleThresholdValidator(
        rules=[TieredScheduleThresholdRequiredNameRule(message="tiered schedule threshold needs a value"), TieredScheduleThresholdNameLengthRule(max_length=32), TieredScheduleThresholdAllowedSegmentRule(allowed=["lenient", "adaptive"]), TieredScheduleThresholdCountryLengthRule(max_length=120), TieredScheduleThresholdCodeLengthRule(max_length=255)],
    )


class TieredScheduleThresholdFactor(Protocol):
    """One step of the tiered schedule threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleThreshold, value: float) -> float: ...


@dataclass
class CountryTieredScheduleThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredScheduleThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredScheduleThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredScheduleThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduleThresholdWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: TieredScheduleThreshold, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredTieredScheduleThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredScheduleThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredScheduleThresholdEngine:
    """Runs the tiered schedule threshold steps in order and keeps a trace of each."""

    steps: list[TieredScheduleThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredScheduleThreshold) -> float:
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

    def evaluate_all(self, items: list[TieredScheduleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_schedule_threshold_engine() -> TieredScheduleThresholdEngine:
    return TieredScheduleThresholdEngine(
        steps=[CountryTieredScheduleThresholdAdjuster(factors={"retail": 0.91, "west": 1.15}), RoundingTieredScheduleThresholdAdjuster(step=5.0), TieredScheduleThresholdWindowDaysOffsetAdjuster(weight=1.75), TieredTieredScheduleThresholdAdjuster(bounds=[380.0, 2381.0, 5963.0, 8560.0], rates=[0.92, 0.87, 0.91, 0.85])],
        trace=[],
        floor=4.5,
        ceiling=38872.1,
    )


@dataclass
class TieredScheduleThresholdView:
    """How screens and exports show a tiered schedule threshold."""

    code_text: str
    name_text: str
    window_days: str
    country: str
    segment: str
    status_label: str


def to_tiered_schedule_threshold_view(item: TieredScheduleThreshold) -> TieredScheduleThresholdView:
    return TieredScheduleThresholdView(
        code_text=truncate(item.code, 80),
        name_text=truncate(item.name, 40),
        window_days=str(item.window_days),
        country=item.country,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schedule_threshold_views(items: list[TieredScheduleThreshold]) -> list[TieredScheduleThresholdView]:
    views: list[TieredScheduleThresholdView] = []
    for item in items:
        views.append(to_tiered_schedule_threshold_view(item))
    return views


def sum_tiered_schedule_threshold_view(view: TieredScheduleThresholdView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class TieredScheduleThresholdReport:
    """Totals of tiered schedule thresholds by country."""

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


def build_tiered_schedule_threshold_report(
    title: str,
    items: list[TieredScheduleThreshold],
    clock: Clock,
) -> TieredScheduleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredScheduleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_schedule_threshold(score: float) -> str:
    """Names the band a tiered schedule threshold score falls in."""
    if score < 24.3:
        return "low"
    if score < 73.7:
        return "critical"
    return "minimal"


def tiered_schedule_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87285.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_schedule_budgets_for_threshold(items: list[RollingScheduleBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_tiered_schedule_thresholds_from_budget(
    items: list[RollingScheduleBudget],
) -> list[TieredScheduleThreshold]:
    out: list[TieredScheduleThreshold] = []
    for item in items:
        derived = new_tiered_schedule_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_tiered_schedule_threshold(item: TieredScheduleThreshold) -> str:
    return normalize_default_schedule_digest_code(item.code)
