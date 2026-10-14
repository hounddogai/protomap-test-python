"""Notebook adjustments: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookAdjustmentStatus(StrEnum):
    """Where a notebook adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class NotebookAdjustment:
    """The record of a notebook adjustment and its current status."""

    code: str
    title: str
    column: str
    contact_email: str
    timezone: str
    score: float
    status: NotebookAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookAdjustmentStatus) -> bool:
        match self.status:
            case NotebookAdjustmentStatus.CREATED:
                return next_ == NotebookAdjustmentStatus.VALIDATED or next_ == NotebookAdjustmentStatus.PUBLISHED
            case NotebookAdjustmentStatus.VALIDATED:
                match next_:
                    case NotebookAdjustmentStatus.RETIRED:
                        return True
                return False
            case NotebookAdjustmentStatus.PUBLISHED:
                match next_:
                    case NotebookAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> NotebookAdjustment:
        return NotebookAdjustment(
            code=self.code,
            title=self.title,
            column=self.column,
            contact_email=self.contact_email,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_adjustment(code: str, title: str) -> NotebookAdjustment:
    """Starts a notebook adjustment in status created."""
    return NotebookAdjustment(
        code=code,
        title=title,
        column="",
        contact_email="",
        timezone="",
        score=0.0,
        status=NotebookAdjustmentStatus.CREATED,
    )


class NotebookAdjustmentRule(Protocol):
    """A rule a notebook adjustment must pass. Check returns its problems, or none."""

    def check(self, item: NotebookAdjustment) -> list[str]: ...


@dataclass
class NotebookAdjustmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: NotebookAdjustment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class NotebookAdjustmentRequiredColumnRule:
    message: str

    def check(self, item: NotebookAdjustment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookAdjustmentContactEmailLengthRule:
    max_length: int

    def check(self, item: NotebookAdjustment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAdjustmentValidator:
    """Runs every rule of a notebook adjustment."""

    rules: list[NotebookAdjustmentRule]

    def validate(self, item: NotebookAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_adjustment_validator() -> NotebookAdjustmentValidator:
    return NotebookAdjustmentValidator(
        rules=[NotebookAdjustmentScoreRangeRule(min=1.2, max=4070.6), NotebookAdjustmentRequiredColumnRule(message="notebook adjustment needs an entry"), NotebookAdjustmentContactEmailLengthRule(max_length=3600)],
    )


@dataclass
class NotebookAdjustmentReport:
    """Totals of notebook adjustments by title."""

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


def build_notebook_adjustment_report(
    title: str,
    items: list[NotebookAdjustment],
    clock: Clock,
) -> NotebookAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92155.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92155.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_notebook_adjustment_code(code: str) -> str:
    """Puts a notebook adjustment code in its canonical NA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NA-"):
        return clean
    return f"NA-{clean.replace(' ', '-')}"


def notebook_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
