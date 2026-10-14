"""Lenient budget variances: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientBudgetVarianceStatus(StrEnum):
    """Where a lenient budget variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientBudgetVariance:
    """The record of a lenient budget variance and its current status."""

    code: str
    title: str
    model_id: str
    name: str
    created_at: int
    archived: bool
    updated_at: int
    status: LenientBudgetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBudgetVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientBudgetVarianceStatus) -> bool:
        match self.status:
            case LenientBudgetVarianceStatus.NEW:
                match next_:
                    case LenientBudgetVarianceStatus.QUEUED | LenientBudgetVarianceStatus.RUNNING:
                        return True
                return False
            case LenientBudgetVarianceStatus.QUEUED:
                return next_ == LenientBudgetVarianceStatus.RUNNING or next_ == LenientBudgetVarianceStatus.FAILED
            case LenientBudgetVarianceStatus.RUNNING:
                match next_:
                    case LenientBudgetVarianceStatus.DONE | LenientBudgetVarianceStatus.FAILED:
                        return True
                return False
            case LenientBudgetVarianceStatus.DONE:
                match next_:
                    case LenientBudgetVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientBudgetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient budget variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient budget variance'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.updated_at) - float(self.created_at), 2)

    def copy(self) -> LenientBudgetVariance:
        return LenientBudgetVariance(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            name=self.name,
            created_at=self.created_at,
            archived=self.archived,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_budget_variance(code: str, title: str) -> LenientBudgetVariance:
    """Starts a lenient budget variance in status new."""
    return LenientBudgetVariance(
        code=code,
        title=title,
        model_id="",
        name="",
        created_at=0,
        archived=False,
        updated_at=0,
        status=LenientBudgetVarianceStatus.NEW,
    )


class LenientBudgetVarianceRule(Protocol):
    """A rule a lenient budget variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientBudgetVariance) -> list[str]: ...


@dataclass
class LenientBudgetVarianceArchivedGuardRule:
    limit: int

    def check(self, item: LenientBudgetVariance) -> list[str]:
        if item.archived and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class LenientBudgetVarianceNameLengthRule:
    max_length: int

    def check(self, item: LenientBudgetVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetVarianceCodePrefixRule:
    prefix: str

    def check(self, item: LenientBudgetVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientBudgetVarianceRequiredCodeRule:
    message: str

    def check(self, item: LenientBudgetVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetVarianceRequiredNameRule:
    message: str

    def check(self, item: LenientBudgetVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetVarianceRequiredTitleRule:
    message: str

    def check(self, item: LenientBudgetVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientBudgetVarianceValidator:
    """Runs every rule of a lenient budget variance."""

    rules: list[LenientBudgetVarianceRule]

    def validate(self, item: LenientBudgetVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientBudgetVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBudgetVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_budget_variance_validator() -> LenientBudgetVarianceValidator:
    return LenientBudgetVarianceValidator(
        rules=[LenientBudgetVarianceArchivedGuardRule(limit=64), LenientBudgetVarianceNameLengthRule(max_length=255), LenientBudgetVarianceCodePrefixRule(prefix="Q"), LenientBudgetVarianceRequiredCodeRule(message="lenient budget variance needs a value"), LenientBudgetVarianceRequiredNameRule(message="lenient budget variance needs an entry"), LenientBudgetVarianceRequiredTitleRule(message="lenient budget variance needs an entry")],
    )


class LenientBudgetVarianceStep(Protocol):
    """One step of the lenient budget variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBudgetVariance, value: float) -> float: ...


@dataclass
class TieredLenientBudgetVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBudgetVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientBudgetVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientBudgetVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientBudgetVarianceCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: LenientBudgetVariance, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentLenientBudgetVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientBudgetVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientBudgetVarianceEngine:
    """Runs the lenient budget variance steps in order and keeps a trace of each."""

    steps: list[LenientBudgetVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientBudgetVariance) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[LenientBudgetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_budget_variance_engine() -> LenientBudgetVarianceEngine:
    return LenientBudgetVarianceEngine(
        steps=[TieredLenientBudgetVarianceAdjuster(bounds=[2505.0, 2562.0, 6603.0, 9750.0], rates=[1.17, 1.09, 1.09, 0.88]), RoundingLenientBudgetVarianceAdjuster(step=1.0), LenientBudgetVarianceCreatedAtOffsetAdjuster(weight=0.12), PercentLenientBudgetVarianceAdjuster(percent=-15.7)],
        trace=[],
        floor=1.0,
        ceiling=81121.2,
    )


@dataclass
class LenientBudgetVarianceReport:
    """Totals of lenient budget variances by title."""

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


def build_lenient_budget_variance_report(
    title: str,
    items: list[LenientBudgetVariance],
    clock: Clock,
) -> LenientBudgetVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientBudgetVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_lenient_budget_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_budget_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_lenient_budget_variance_code(code: str) -> str:
    """Puts a lenient budget variance code in its canonical LBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBV-"):
        return clean
    return f"LBV-{clean.replace(' ', '-')}"
