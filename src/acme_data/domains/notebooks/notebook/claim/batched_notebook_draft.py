"""Batched notebook drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedNotebookDraftStatus(StrEnum):
    """Where a batched notebook draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedNotebookDraft:
    """One batched notebook draft, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    quantity: int
    accuracy: float
    budget: float
    threshold: float
    status: BatchedNotebookDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookDraftStatus) -> bool:
        match self.status:
            case BatchedNotebookDraftStatus.DRAFT:
                return next_ == BatchedNotebookDraftStatus.PENDING or next_ == BatchedNotebookDraftStatus.SUSPENDED
            case BatchedNotebookDraftStatus.PENDING:
                match next_:
                    case BatchedNotebookDraftStatus.CLOSED:
                        return True
                return False
            case BatchedNotebookDraftStatus.ACTIVE:
                return next_ == BatchedNotebookDraftStatus.SUSPENDED or next_ == BatchedNotebookDraftStatus.CLOSED
            case BatchedNotebookDraftStatus.SUSPENDED:
                return next_ == BatchedNotebookDraftStatus.CLOSED
        return False

    def move_to(self, next_: BatchedNotebookDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched notebook draft'} {self.code}"

    def projected_total(self) -> float:
        return round(self.threshold - self.accuracy, 2)

    def copy(self) -> BatchedNotebookDraft:
        return BatchedNotebookDraft(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            quantity=self.quantity,
            accuracy=self.accuracy,
            budget=self.budget,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_notebook_draft(code: str, name: str) -> BatchedNotebookDraft:
    """Starts a batched notebook draft in status draft."""
    return BatchedNotebookDraft(
        code=code,
        name=name,
        pinned=False,
        quantity=0,
        accuracy=0.0,
        budget=0.0,
        threshold=0.0,
        status=BatchedNotebookDraftStatus.DRAFT,
    )


class BatchedNotebookDraftRule(Protocol):
    """A rule a batched notebook draft must pass. Check returns its problems, or none."""

    def check(self, item: BatchedNotebookDraft) -> list[str]: ...


@dataclass
class BatchedNotebookDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookDraftRequiredCodeRule:
    message: str

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookDraftRequiredNameRule:
    message: str

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookDraftCodeLengthRule:
    max_length: int

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedNotebookDraftThresholdRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedNotebookDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class BatchedNotebookDraftValidator:
    """Runs every rule of a batched notebook draft."""

    rules: list[BatchedNotebookDraftRule]

    def validate(self, item: BatchedNotebookDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedNotebookDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedNotebookDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_notebook_draft_validator() -> BatchedNotebookDraftValidator:
    return BatchedNotebookDraftValidator(
        rules=[BatchedNotebookDraftBudgetRangeRule(min=7.9, max=568.9), BatchedNotebookDraftRequiredCodeRule(message="batched notebook draft needs this field"), BatchedNotebookDraftRequiredNameRule(message="batched notebook draft needs this field"), BatchedNotebookDraftCodeLengthRule(max_length=1000), BatchedNotebookDraftThresholdRangeRule(min=6.9, max=3266.9), BatchedNotebookDraftAllowedCodeRule(allowed=["primary", "strict"])],
    )


class BatchedNotebookDraftAdjuster(Protocol):
    """One step of the batched notebook draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float: ...


@dataclass
class BatchedNotebookDraftThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class NameBatchedNotebookDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedNotebookDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedNotebookDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedNotebookDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedNotebookDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedNotebookDraftEngine:
    """Runs the batched notebook draft steps in order and keeps a trace of each."""

    steps: list[BatchedNotebookDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedNotebookDraft) -> float:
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

    def evaluate_all(self, items: list[BatchedNotebookDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_notebook_draft_engine() -> BatchedNotebookDraftEngine:
    return BatchedNotebookDraftEngine(
        steps=[BatchedNotebookDraftThresholdOffsetAdjuster(weight=0.94), NameBatchedNotebookDraftAdjuster(factors={"west": 1.27, "south": 0.86}), PercentBatchedNotebookDraftAdjuster(percent=-23.3), RoundingBatchedNotebookDraftAdjuster(step=1.0), MinimumBatchedNotebookDraftAdjuster(minimum=25.3)],
        trace=[],
        floor=4.6,
        ceiling=54298.1,
    )


@dataclass
class BatchedNotebookDraftView:
    """How screens and exports show a batched notebook draft."""

    code: str
    name_text: str
    pinned: str
    quantity: str
    accuracy_text: str
    budget: str
    threshold_text: str
    status_label: str


def to_batched_notebook_draft_view(item: BatchedNotebookDraft) -> BatchedNotebookDraftView:
    return BatchedNotebookDraftView(
        code=item.code,
        name_text=item.name,
        pinned=f"{item.pinned}",
        quantity=str(item.quantity),
        accuracy_text=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_notebook_draft_views(items: list[BatchedNotebookDraft]) -> list[BatchedNotebookDraftView]:
    views: list[BatchedNotebookDraftView] = []
    for item in items:
        views.append(to_batched_notebook_draft_view(item))
    return views


def sum_batched_notebook_draft_view(view: BatchedNotebookDraftView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_accuracy = float(view.accuracy_text)
    parsed_budget = float(view.budget)
    return float(parsed_quantity) + parsed_accuracy + parsed_budget


@dataclass
class BatchedNotebookDraftReport:
    """Totals of batched notebook drafts by name."""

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


def build_batched_notebook_draft_report(
    title: str,
    items: list[BatchedNotebookDraft],
    clock: Clock,
) -> BatchedNotebookDraftReport:
    groups: dict[str, list[BatchedNotebookDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedNotebookDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return BatchedNotebookDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_notebook_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def batched_notebook_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_notebook_draft_code(code: str) -> str:
    """Puts a batched notebook draft code in its canonical BND- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BND-"):
        return clean
    return f"BND-{clean.replace(' ', '-')}"


def classify_batched_notebook_draft(score: float) -> str:
    """Names the band a batched notebook draft score falls in."""
    if score < 36.0:
        return "medium"
    if score < 50.2:
        return "ok"
    if score < 98.7:
        return "low"
    return "critical"
