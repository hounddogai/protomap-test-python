"""Capped check run budgets: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCheckRunBudgetStatus(StrEnum):
    """Where a capped check run budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedCheckRunBudget:
    """A capped check run budget. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    timezone: str
    watermark: int
    tags: list[str]
    created_at: int
    name: str
    margin: float
    status: CappedCheckRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunBudgetStatus) -> bool:
        match self.status:
            case CappedCheckRunBudgetStatus.IDLE:
                return next_ == CappedCheckRunBudgetStatus.READY
            case CappedCheckRunBudgetStatus.WARMING:
                match next_:
                    case CappedCheckRunBudgetStatus.DRAINING | CappedCheckRunBudgetStatus.STOPPED:
                        return True
                return False
            case CappedCheckRunBudgetStatus.READY:
                return next_ == CappedCheckRunBudgetStatus.DRAINING or next_ == CappedCheckRunBudgetStatus.STOPPED
            case CappedCheckRunBudgetStatus.DRAINING:
                return next_ == CappedCheckRunBudgetStatus.STOPPED
        return False

    def move_to(self, next_: CappedCheckRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(self.margin + float(self.watermark), 2)

    def copy(self) -> CappedCheckRunBudget:
        return CappedCheckRunBudget(
            code=self.code,
            label=self.label,
            currency=self.currency,
            timezone=self.timezone,
            watermark=self.watermark,
            tags=self.tags,
            created_at=self.created_at,
            name=self.name,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_check_run_budget(code: str, label: str) -> CappedCheckRunBudget:
    """Starts a capped check run budget in status idle."""
    return CappedCheckRunBudget(
        code=code,
        label=label,
        currency="",
        timezone="",
        watermark=0,
        tags=[],
        created_at=0,
        name="",
        margin=0.0,
        status=CappedCheckRunBudgetStatus.IDLE,
    )


class CappedCheckRunBudgetRule(Protocol):
    """A rule a capped check run budget must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunBudget) -> list[str]: ...


@dataclass
class CappedCheckRunBudgetCurrencyLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunBudgetTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunBudgetCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCheckRunBudgetRequiredCurrencyRule:
    message: str

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunBudgetWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CappedCheckRunBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedCheckRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class CappedCheckRunBudgetValidator:
    """Runs every rule of a capped check run budget."""

    rules: list[CappedCheckRunBudgetRule]

    def validate(self, item: CappedCheckRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCheckRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_budget_validator() -> CappedCheckRunBudgetValidator:
    return CappedCheckRunBudgetValidator(
        rules=[CappedCheckRunBudgetCurrencyLengthRule(max_length=1000), CappedCheckRunBudgetTimezoneLengthRule(max_length=255), CappedCheckRunBudgetCreatedAtRangeRule(min=16, max=1000), CappedCheckRunBudgetRequiredCurrencyRule(message="capped check run budget needs a value"), CappedCheckRunBudgetWatermarkRangeRule(min=16, max=120), CappedCheckRunBudgetAllowedLabelRule(allowed=["regional", "regional"])],
    )


class CappedCheckRunBudgetAdjuster(Protocol):
    """One step of the capped check run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCheckRunBudget, value: float) -> float: ...


@dataclass
class LabelCappedCheckRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedCheckRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedCheckRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCheckRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedCheckRunBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCheckRunBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCheckRunBudgetEngine:
    """Runs the capped check run budget steps in order and keeps a trace of each."""

    steps: list[CappedCheckRunBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedCheckRunBudget) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CappedCheckRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_check_run_budget_engine(flags: Registry) -> CappedCheckRunBudgetEngine:
    return CappedCheckRunBudgetEngine(
        steps=[LabelCappedCheckRunBudgetAdjuster(factors={"retail": 1.31}), FlaggedCappedCheckRunBudgetAdjuster(flags=flags, flag="capped-check-run-budget-fallback", percent=9.7), PercentCappedCheckRunBudgetAdjuster(percent=0.6)],
        trace=[],
        floor=3.0,
        ceiling=7809.6,
    )


@dataclass
class CappedCheckRunBudgetReport:
    """Totals of capped check run budgets by label."""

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


def build_capped_check_run_budget_report(
    title: str,
    items: list[CappedCheckRunBudget],
    clock: Clock,
) -> CappedCheckRunBudgetReport:
    groups: dict[str, list[CappedCheckRunBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCheckRunBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CappedCheckRunBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_check_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_capped_check_run_budget(score: float) -> str:
    """Names the band a capped check run budget score falls in."""
    if score < 32.3:
        return "ok"
    if score < 49.2:
        return "watch"
    if score < 93.9:
        return "minimal"
    return "high"
