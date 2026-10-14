"""Manual classification windows: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualClassificationWindowStatus(StrEnum):
    """Where a manual classification window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualClassificationWindow:
    """A manual classification window as the classification team keeps it."""

    code: str
    title: str
    owner_id: str
    starts_at: int
    amount: float
    status: ManualClassificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualClassificationWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualClassificationWindowStatus) -> bool:
        match self.status:
            case ManualClassificationWindowStatus.NEW:
                match next_:
                    case ManualClassificationWindowStatus.QUEUED | ManualClassificationWindowStatus.FAILED:
                        return True
                return False
            case ManualClassificationWindowStatus.QUEUED:
                return next_ == ManualClassificationWindowStatus.DONE
            case ManualClassificationWindowStatus.RUNNING:
                match next_:
                    case ManualClassificationWindowStatus.DONE | ManualClassificationWindowStatus.FAILED:
                        return True
                return False
            case ManualClassificationWindowStatus.DONE:
                match next_:
                    case ManualClassificationWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualClassificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual classification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'manual classification window'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.starts_at) * self.amount, 2)

    def copy(self) -> ManualClassificationWindow:
        return ManualClassificationWindow(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            starts_at=self.starts_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_classification_window(code: str, title: str) -> ManualClassificationWindow:
    """Starts a manual classification window in status new."""
    return ManualClassificationWindow(
        code=code,
        title=title,
        owner_id="",
        starts_at=0,
        amount=0.0,
        status=ManualClassificationWindowStatus.NEW,
    )


class ManualClassificationWindowRule(Protocol):
    """A rule a manual classification window must pass. Check returns its problems, or none."""

    def check(self, item: ManualClassificationWindow) -> list[str]: ...


@dataclass
class ManualClassificationWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualClassificationWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualClassificationWindowRequiredTitleRule:
    message: str

    def check(self, item: ManualClassificationWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualClassificationWindowCodeLengthRule:
    max_length: int

    def check(self, item: ManualClassificationWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualClassificationWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: ManualClassificationWindow) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ManualClassificationWindowTitleLengthRule:
    max_length: int

    def check(self, item: ManualClassificationWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualClassificationWindowValidator:
    """Runs every rule of a manual classification window."""

    rules: list[ManualClassificationWindowRule]

    def validate(self, item: ManualClassificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualClassificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualClassificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_classification_window_validator() -> ManualClassificationWindowValidator:
    return ManualClassificationWindowValidator(
        rules=[ManualClassificationWindowRequiredOwnerIdRule(message="manual classification window needs a value"), ManualClassificationWindowRequiredTitleRule(message="manual classification window needs an entry"), ManualClassificationWindowCodeLengthRule(max_length=86400), ManualClassificationWindowAmountRangeRule(min=2.1, max=4575.6), ManualClassificationWindowTitleLengthRule(max_length=1000)],
    )


@dataclass
class ManualClassificationWindowReport:
    """Totals of manual classification windows by title."""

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


def build_manual_classification_window_report(
    title: str,
    items: list[ManualClassificationWindow],
    clock: Clock,
) -> ManualClassificationWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualClassificationWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_classification_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_manual_classification_window(score: float) -> str:
    """Names the band a manual classification window score falls in."""
    if score < 6.7:
        return "elevated"
    if score < 29.5:
        return "critical"
    if score < 57.1:
        return "high"
    if score < 83.4:
        return "minimal"
    return "low"
