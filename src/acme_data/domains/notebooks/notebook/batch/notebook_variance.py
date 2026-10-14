"""Notebook variances: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookVarianceStatus(StrEnum):
    """Where a notebook variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookVariance:
    """A notebook variance. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    checksum: str
    expires_at: int
    approved: bool
    status: NotebookVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookVarianceStatus) -> bool:
        match self.status:
            case NotebookVarianceStatus.PROPOSED:
                match next_:
                    case NotebookVarianceStatus.REJECTED | NotebookVarianceStatus.WITHDRAWN:
                        return True
                return False
            case NotebookVarianceStatus.APPROVED:
                match next_:
                    case NotebookVarianceStatus.REJECTED | NotebookVarianceStatus.WITHDRAWN:
                        return True
                return False
            case NotebookVarianceStatus.REJECTED:
                match next_:
                    case NotebookVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.limit), 2)

    def copy(self) -> NotebookVariance:
        return NotebookVariance(
            code=self.code,
            name=self.name,
            limit=self.limit,
            checksum=self.checksum,
            expires_at=self.expires_at,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_variance(code: str, name: str) -> NotebookVariance:
    """Starts a notebook variance in status proposed."""
    return NotebookVariance(
        code=code,
        name=name,
        limit=0,
        checksum="",
        expires_at=0,
        approved=False,
        status=NotebookVarianceStatus.PROPOSED,
    )


class NotebookVarianceRule(Protocol):
    """A rule a notebook variance must pass. Check returns its problems, or none."""

    def check(self, item: NotebookVariance) -> list[str]: ...


@dataclass
class NotebookVarianceChecksumLengthRule:
    max_length: int

    def check(self, item: NotebookVariance) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookVarianceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookVariance) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookVarianceApprovedGuardRule:
    limit: int

    def check(self, item: NotebookVariance) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class NotebookVarianceValidator:
    """Runs every rule of a notebook variance."""

    rules: list[NotebookVarianceRule]

    def validate(self, item: NotebookVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_variance_validator() -> NotebookVarianceValidator:
    return NotebookVarianceValidator(
        rules=[NotebookVarianceChecksumLengthRule(max_length=86400), NotebookVarianceExpiresAtRangeRule(min=32, max=80), NotebookVarianceApprovedGuardRule(limit=120)],
    )


class NotebookVarianceModifier(Protocol):
    """One step of the notebook variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookVariance, value: float) -> float: ...


@dataclass
class RoundingNotebookVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredNotebookVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookVarianceLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: NotebookVariance, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class CapNotebookVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameNotebookVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: NotebookVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookVarianceEngine:
    """Runs the notebook variance steps in order and keeps a trace of each."""

    steps: list[NotebookVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookVariance) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_variance_engine() -> NotebookVarianceEngine:
    return NotebookVarianceEngine(
        steps=[RoundingNotebookVarianceAdjuster(step=1.0), TieredNotebookVarianceAdjuster(bounds=[2048.0, 2994.0, 4675.0, 9435.0], rates=[1.05, 0.95, 1.04, 0.86]), NotebookVarianceLimitOffsetAdjuster(weight=2.0), CapNotebookVarianceAdjuster(cap=44987.0), NameNotebookVarianceAdjuster(factors={"retail": 1.33})],
        trace=[],
        floor=1.6,
        ceiling=99723.6,
    )


@dataclass
class NotebookVarianceReport:
    """Totals of notebook variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_notebook_variance_report(
    title: str,
    items: list[NotebookVariance],
    clock: Clock,
) -> NotebookVarianceReport:
    groups: dict[str, list[NotebookVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return NotebookVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_notebook_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
