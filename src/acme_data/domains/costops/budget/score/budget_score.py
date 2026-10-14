"""Budget scores: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetScoreStatus(StrEnum):
    """Where a budget score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetScore:
    """One budget score, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    batch_size: int
    pinned: bool
    summary: str
    dataset_id: str
    contact_email: str
    status: BudgetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetScoreStatus) -> bool:
        match self.status:
            case BudgetScoreStatus.PLANNED:
                match next_:
                    case BudgetScoreStatus.IN_PROGRESS:
                        return True
                return False
            case BudgetScoreStatus.SCHEDULED:
                match next_:
                    case BudgetScoreStatus.IN_PROGRESS:
                        return True
                return False
            case BudgetScoreStatus.IN_PROGRESS:
                return next_ == BudgetScoreStatus.COMPLETED or next_ == BudgetScoreStatus.CANCELLED
            case BudgetScoreStatus.COMPLETED:
                match next_:
                    case BudgetScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> BudgetScore:
        return BudgetScore(
            code=self.code,
            name=self.name,
            description=self.description,
            batch_size=self.batch_size,
            pinned=self.pinned,
            summary=self.summary,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_score(code: str, name: str) -> BudgetScore:
    """Starts a budget score in status planned."""
    return BudgetScore(
        code=code,
        name=name,
        description="",
        batch_size=0,
        pinned=False,
        summary="",
        dataset_id="",
        contact_email="",
        status=BudgetScoreStatus.PLANNED,
    )


class BudgetScoreRule(Protocol):
    """A rule a budget score must pass. Check returns its problems, or none."""

    def check(self, item: BudgetScore) -> list[str]: ...


@dataclass
class BudgetScoreDescriptionLengthRule:
    max_length: int

    def check(self, item: BudgetScore) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetScoreCodeLengthRule:
    max_length: int

    def check(self, item: BudgetScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetScoreSummaryLengthRule:
    max_length: int

    def check(self, item: BudgetScore) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetScoreBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BudgetScore) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BudgetScoreValidator:
    """Runs every rule of a budget score."""

    rules: list[BudgetScoreRule]

    def validate(self, item: BudgetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_score_validator() -> BudgetScoreValidator:
    return BudgetScoreValidator(
        rules=[BudgetScoreDescriptionLengthRule(max_length=80), BudgetScoreCodeLengthRule(max_length=1000), BudgetScoreSummaryLengthRule(max_length=120), BudgetScoreBatchSizeRangeRule(min=80, max=80)],
    )


class BudgetScoreAdjuster(Protocol):
    """One step of the budget score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetScore, value: float) -> float: ...


@dataclass
class BudgetScoreBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: BudgetScore, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class RoundingBudgetScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBudgetScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBudgetScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBudgetScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetScoreEngine:
    """Runs the budget score steps in order and keeps a trace of each."""

    steps: list[BudgetScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetScore) -> float:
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

    def evaluate_all(self, items: list[BudgetScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_score_engine() -> BudgetScoreEngine:
    return BudgetScoreEngine(
        steps=[BudgetScoreBatchSizeOffsetAdjuster(weight=1.69), RoundingBudgetScoreAdjuster(step=1.0), MinimumBudgetScoreAdjuster(minimum=14.1), CapBudgetScoreAdjuster(cap=22773.0), PercentBudgetScoreAdjuster(percent=17.8)],
        trace=[],
        floor=0.6,
        ceiling=19340.3,
    )


@dataclass
class BudgetScoreView:
    """How screens and exports show a budget score."""

    code: str
    name: str
    description: str
    batch_size: str
    pinned_text: str
    summary: str
    dataset_id: str
    contact_email: str
    status_label: str


def to_budget_score_view(item: BudgetScore) -> BudgetScoreView:
    return BudgetScoreView(
        code=truncate(item.code, 120),
        name=item.name,
        description=item.description,
        batch_size=str(item.batch_size),
        pinned_text=f"{item.pinned}",
        summary=item.summary,
        dataset_id=item.dataset_id,
        contact_email=truncate(item.contact_email, 120),
        status_label=f"{item.status}".upper(),
    )


def to_budget_score_views(items: list[BudgetScore]) -> list[BudgetScoreView]:
    views: list[BudgetScoreView] = []
    for item in items:
        views.append(to_budget_score_view(item))
    return views


def sum_budget_score_view(view: BudgetScoreView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class BudgetScoreReport:
    """Totals of budget scores by name."""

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


def build_budget_score_report(title: str, items: list[BudgetScore], clock: Clock) -> BudgetScoreReport:
    groups: dict[str, list[BudgetScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BudgetScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def budget_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def budget_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26431.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26431.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_budget_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
