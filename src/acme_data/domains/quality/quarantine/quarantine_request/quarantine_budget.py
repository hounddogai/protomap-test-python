"""Quarantine budgets: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QuarantineBudgetStatus(StrEnum):
    """Where a quarantine budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineBudget:
    """One quarantine budget, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    batch_size: int
    category: str
    reviewer: str
    threshold: float
    status: QuarantineBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineBudgetStatus) -> bool:
        match self.status:
            case QuarantineBudgetStatus.PLANNED:
                return next_ == QuarantineBudgetStatus.SCHEDULED or next_ == QuarantineBudgetStatus.IN_PROGRESS
            case QuarantineBudgetStatus.SCHEDULED:
                match next_:
                    case QuarantineBudgetStatus.CANCELLED:
                        return True
                return False
            case QuarantineBudgetStatus.IN_PROGRESS:
                match next_:
                    case QuarantineBudgetStatus.COMPLETED | QuarantineBudgetStatus.CANCELLED:
                        return True
                return False
            case QuarantineBudgetStatus.COMPLETED:
                match next_:
                    case QuarantineBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine budget'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.batch_size) + self.threshold, 2)

    def copy(self) -> QuarantineBudget:
        return QuarantineBudget(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            batch_size=self.batch_size,
            category=self.category,
            reviewer=self.reviewer,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_quarantine_budget(code: str, title: str) -> QuarantineBudget:
    """Starts a quarantine budget in status planned."""
    return QuarantineBudget(
        code=code,
        title=title,
        attributes={},
        batch_size=0,
        category="",
        reviewer="",
        threshold=0.0,
        status=QuarantineBudgetStatus.PLANNED,
    )


class QuarantineBudgetAdjuster(Protocol):
    """One step of the quarantine budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineBudget, value: float) -> float: ...


@dataclass
class PercentQuarantineBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryQuarantineBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: QuarantineBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQuarantineBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QuarantineBudgetEngine:
    """Runs the quarantine budget steps in order and keeps a trace of each."""

    steps: list[QuarantineBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QuarantineBudget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[QuarantineBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_quarantine_budget_engine() -> QuarantineBudgetEngine:
    return QuarantineBudgetEngine(
        steps=[PercentQuarantineBudgetAdjuster(percent=-12.8), CategoryQuarantineBudgetAdjuster(factors={"retail": 0.7, "north": 1.23}), CapQuarantineBudgetAdjuster(cap=32063.0)],
        trace=[],
        floor=2.2,
        ceiling=54872.8,
    )


@dataclass
class QuarantineBudgetView:
    """How screens and exports show a quarantine budget."""

    code_text: str
    title: str
    batch_size: str
    category: str
    reviewer_text: str
    threshold: str
    status_label: str


def to_quarantine_budget_view(item: QuarantineBudget) -> QuarantineBudgetView:
    return QuarantineBudgetView(
        code_text=item.code,
        title=truncate(item.title, 80),
        batch_size=str(item.batch_size),
        category=item.category,
        reviewer_text=item.reviewer,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_budget_views(items: list[QuarantineBudget]) -> list[QuarantineBudgetView]:
    views: list[QuarantineBudgetView] = []
    for item in items:
        views.append(to_quarantine_budget_view(item))
    return views


def sum_quarantine_budget_view(view: QuarantineBudgetView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_threshold = float(view.threshold)
    return float(parsed_batch_size) + parsed_threshold


def quarantine_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_quarantine_budget_code(code: str) -> str:
    """Puts a quarantine budget code in its canonical QB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QB-"):
        return clean
    return f"QB-{clean.replace(' ', '-')}"
