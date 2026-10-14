"""Primary notebook exceptions: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryNotebookExceptionStatus(StrEnum):
    """Where a primary notebook exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryNotebookException:
    """One primary notebook exception, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    approved: bool
    row_count: int
    status: PrimaryNotebookExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryNotebookExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryNotebookExceptionStatus) -> bool:
        match self.status:
            case PrimaryNotebookExceptionStatus.CREATED:
                return next_ == PrimaryNotebookExceptionStatus.VALIDATED or next_ == PrimaryNotebookExceptionStatus.PUBLISHED
            case PrimaryNotebookExceptionStatus.VALIDATED:
                return next_ == PrimaryNotebookExceptionStatus.PUBLISHED or next_ == PrimaryNotebookExceptionStatus.RETIRED
            case PrimaryNotebookExceptionStatus.PUBLISHED:
                match next_:
                    case PrimaryNotebookExceptionStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryNotebookExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary notebook exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> PrimaryNotebookException:
        return PrimaryNotebookException(
            code=self.code,
            title=self.title,
            tags=self.tags,
            approved=self.approved,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_notebook_exception(code: str, title: str) -> PrimaryNotebookException:
    """Starts a primary notebook exception in status created."""
    return PrimaryNotebookException(
        code=code,
        title=title,
        tags=[],
        approved=False,
        row_count=0,
        status=PrimaryNotebookExceptionStatus.CREATED,
    )


class PrimaryNotebookExceptionFactor(Protocol):
    """One step of the primary notebook exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryNotebookException, value: float) -> float: ...


@dataclass
class MinimumPrimaryNotebookExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryNotebookException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryNotebookExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryNotebookException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryNotebookExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryNotebookException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePrimaryNotebookExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryNotebookException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryNotebookExceptionEngine:
    """Runs the primary notebook exception steps in order and keeps a trace of each."""

    steps: list[PrimaryNotebookExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryNotebookException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryNotebookException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_notebook_exception_engine() -> PrimaryNotebookExceptionEngine:
    return PrimaryNotebookExceptionEngine(
        steps=[MinimumPrimaryNotebookExceptionAdjuster(minimum=24.8), PercentPrimaryNotebookExceptionAdjuster(percent=12.1), RoundingPrimaryNotebookExceptionAdjuster(step=1.0), TitlePrimaryNotebookExceptionAdjuster(factors={"north": 0.91})],
        trace=[],
        floor=1.3,
        ceiling=44242.5,
    )


@dataclass
class PrimaryNotebookExceptionView:
    """How screens and exports show a primary notebook exception."""

    code: str
    title_text: str
    approved_text: str
    row_count_text: str
    status_label: str


def to_primary_notebook_exception_view(item: PrimaryNotebookException) -> PrimaryNotebookExceptionView:
    return PrimaryNotebookExceptionView(
        code=item.code,
        title_text=item.title,
        approved_text=f"{item.approved}",
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_primary_notebook_exception_views(
    items: list[PrimaryNotebookException],
) -> list[PrimaryNotebookExceptionView]:
    views: list[PrimaryNotebookExceptionView] = []
    for item in items:
        views.append(to_primary_notebook_exception_view(item))
    return views


def sum_primary_notebook_exception_view(view: PrimaryNotebookExceptionView) -> float:
    parsed_row_count = int(view.row_count_text)
    return float(parsed_row_count)


@dataclass
class PrimaryNotebookExceptionReport:
    """Totals of primary notebook exceptions by title."""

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


def build_primary_notebook_exception_report(
    title: str,
    items: list[PrimaryNotebookException],
    clock: Clock,
) -> PrimaryNotebookExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryNotebookExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_notebook_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_notebook_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80448.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80448.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_notebook_exception_code(code: str) -> str:
    """Puts a primary notebook exception code in its canonical PNE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PNE-"):
        return clean
    return f"PNE-{clean.replace(' ', '-')}"


def classify_primary_notebook_exception(score: float) -> str:
    """Names the band a primary notebook exception score falls in."""
    if score < 38.2:
        return "minimal"
    if score < 59.7:
        return "medium"
    if score < 67.2:
        return "elevated"
    if score < 82.5:
        return "high"
    return "ok"
