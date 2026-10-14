"""Expectation bundles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationBundleStatus(StrEnum):
    """Where a expectation bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExpectationBundle:
    """A expectation bundle as the expectation team keeps it."""

    code: str
    title: str
    ratio: float
    discount: float
    category: str
    window_days: int
    reviewer: str
    segment: str
    retries: int
    status: ExpectationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationBundleStatus) -> bool:
        match self.status:
            case ExpectationBundleStatus.REQUESTED:
                match next_:
                    case ExpectationBundleStatus.REVOKED:
                        return True
                return False
            case ExpectationBundleStatus.GRANTED:
                match next_:
                    case ExpectationBundleStatus.REVOKED:
                        return True
                return False
            case ExpectationBundleStatus.REVOKED:
                match next_:
                    case ExpectationBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'expectation bundle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.window_days) * float(self.retries), 2)

    def copy(self) -> ExpectationBundle:
        return ExpectationBundle(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            discount=self.discount,
            category=self.category,
            window_days=self.window_days,
            reviewer=self.reviewer,
            segment=self.segment,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_expectation_bundle(code: str, title: str) -> ExpectationBundle:
    """Starts a expectation bundle in status requested."""
    return ExpectationBundle(
        code=code,
        title=title,
        ratio=0.0,
        discount=0.0,
        category="",
        window_days=0,
        reviewer="",
        segment="",
        retries=0,
        status=ExpectationBundleStatus.REQUESTED,
    )


class ExpectationBundleRule(Protocol):
    """A rule a expectation bundle must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationBundle) -> list[str]: ...


@dataclass
class ExpectationBundleTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationBundleRatioRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationBundle) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ExpectationBundleCategoryLengthRule:
    max_length: int

    def check(self, item: ExpectationBundle) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationBundleValidator:
    """Runs every rule of a expectation bundle."""

    rules: list[ExpectationBundleRule]

    def validate(self, item: ExpectationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_bundle_validator() -> ExpectationBundleValidator:
    return ExpectationBundleValidator(
        rules=[ExpectationBundleTitleLengthRule(max_length=32), ExpectationBundleRatioRangeRule(min=9.1, max=2655.3), ExpectationBundleCategoryLengthRule(max_length=64)],
    )


class ExpectationBundleFactor(Protocol):
    """One step of the expectation bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationBundle, value: float) -> float: ...


@dataclass
class FlaggedExpectationBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumExpectationBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExpectationBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExpectationBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExpectationBundleEngine:
    """Runs the expectation bundle steps in order and keeps a trace of each."""

    steps: list[ExpectationBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExpectationBundle) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_expectation_bundle_engine(flags: Registry) -> ExpectationBundleEngine:
    return ExpectationBundleEngine(
        steps=[FlaggedExpectationBundleAdjuster(flags=flags, flag="expectation-bundle-regional", percent=1.3), MinimumExpectationBundleAdjuster(minimum=19.9), CapExpectationBundleAdjuster(cap=18576.0)],
        trace=[],
        floor=0.2,
        ceiling=65211.0,
    )


@dataclass
class ExpectationBundleReport:
    """Totals of expectation bundles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_expectation_bundle_report(
    title: str,
    items: list[ExpectationBundle],
    clock: Clock,
) -> ExpectationBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_expectation_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34043.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34043.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_bundle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
