"""Dimension assignments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionAssignmentStatus(StrEnum):
    """Where a dimension assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DimensionAssignment:
    """One dimension assignment, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    model_id: str
    minimum: float
    weight: float
    priority: int
    notes: str
    drift: float
    null_ratio: float
    approved: bool
    status: DimensionAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DimensionAssignmentStatus) -> bool:
        match self.status:
            case DimensionAssignmentStatus.NEW:
                return next_ == DimensionAssignmentStatus.RUNNING or next_ == DimensionAssignmentStatus.DONE
            case DimensionAssignmentStatus.QUEUED:
                match next_:
                    case DimensionAssignmentStatus.RUNNING | DimensionAssignmentStatus.FAILED:
                        return True
                return False
            case DimensionAssignmentStatus.RUNNING:
                return next_ == DimensionAssignmentStatus.DONE
            case DimensionAssignmentStatus.DONE:
                return next_ == DimensionAssignmentStatus.FAILED
        return False

    def move_to(self, next_: DimensionAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dimension assignment'} {self.code}"

    def effective_total(self) -> float:
        return round(self.null_ratio + float(self.priority), 2)

    def copy(self) -> DimensionAssignment:
        return DimensionAssignment(
            code=self.code,
            name=self.name,
            category=self.category,
            model_id=self.model_id,
            minimum=self.minimum,
            weight=self.weight,
            priority=self.priority,
            notes=self.notes,
            drift=self.drift,
            null_ratio=self.null_ratio,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_dimension_assignment(code: str, name: str) -> DimensionAssignment:
    """Starts a dimension assignment in status new."""
    return DimensionAssignment(
        code=code,
        name=name,
        category="",
        model_id="",
        minimum=0.0,
        weight=0.0,
        priority=0,
        notes="",
        drift=0.0,
        null_ratio=0.0,
        approved=False,
        status=DimensionAssignmentStatus.NEW,
    )


class DimensionAssignmentRule(Protocol):
    """A rule a dimension assignment must pass. Check returns its problems, or none."""

    def check(self, item: DimensionAssignment) -> list[str]: ...


@dataclass
class DimensionAssignmentRequiredCategoryRule:
    message: str

    def check(self, item: DimensionAssignment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAssignmentApprovedGuardRule:
    limit: float

    def check(self, item: DimensionAssignment) -> list[str]:
        if item.approved and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while approved"]
        return []


@dataclass
class DimensionAssignmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: DimensionAssignment) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DimensionAssignmentCategoryLengthRule:
    max_length: int

    def check(self, item: DimensionAssignment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAssignmentValidator:
    """Runs every rule of a dimension assignment."""

    rules: list[DimensionAssignmentRule]

    def validate(self, item: DimensionAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_assignment_validator() -> DimensionAssignmentValidator:
    return DimensionAssignmentValidator(
        rules=[DimensionAssignmentRequiredCategoryRule(message="dimension assignment needs a value"), DimensionAssignmentApprovedGuardRule(limit=6.4), DimensionAssignmentWeightRangeRule(min=9.7, max=1463.2), DimensionAssignmentCategoryLengthRule(max_length=3600)],
    )


class DimensionAssignmentAdjuster(Protocol):
    """One step of the dimension assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionAssignment, value: float) -> float: ...


@dataclass
class RoundingDimensionAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDimensionAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDimensionAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDimensionAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDimensionAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionAssignmentPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: DimensionAssignment, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class DimensionAssignmentEngine:
    """Runs the dimension assignment steps in order and keeps a trace of each."""

    steps: list[DimensionAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionAssignment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[DimensionAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_assignment_engine() -> DimensionAssignmentEngine:
    return DimensionAssignmentEngine(
        steps=[RoundingDimensionAssignmentAdjuster(step=1.0), MinimumDimensionAssignmentAdjuster(minimum=24.0), CapDimensionAssignmentAdjuster(cap=37456.0), TieredDimensionAssignmentAdjuster(bounds=[2308.0, 9005.0, 9959.0], rates=[0.9, 1.04, 0.99]), PercentDimensionAssignmentAdjuster(percent=22.6), DimensionAssignmentPriorityOffsetAdjuster(weight=1.35)],
        trace=[],
        floor=2.6,
        ceiling=90578.4,
    )


@dataclass
class DimensionAssignmentView:
    """How screens and exports show a dimension assignment."""

    code: str
    name: str
    category: str
    model_id: str
    minimum: str
    weight_text: str
    priority: str
    notes_text: str
    drift: str
    null_ratio_text: str
    approved: str
    status_label: str


def to_dimension_assignment_view(item: DimensionAssignment) -> DimensionAssignmentView:
    return DimensionAssignmentView(
        code=item.code,
        name=item.name,
        category=truncate(item.category, 80),
        model_id=item.model_id,
        minimum=format(item.minimum, ".2f"),
        weight_text=format(item.weight, ".2f"),
        priority=str(item.priority),
        notes_text=item.notes,
        drift=format(item.drift, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_dimension_assignment_views(items: list[DimensionAssignment]) -> list[DimensionAssignmentView]:
    views: list[DimensionAssignmentView] = []
    for item in items:
        views.append(to_dimension_assignment_view(item))
    return views


def sum_dimension_assignment_view(view: DimensionAssignmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_weight = float(view.weight_text)
    parsed_priority = int(view.priority)
    return parsed_minimum + parsed_weight + float(parsed_priority)


@dataclass
class DimensionAssignmentReport:
    """Totals of dimension assignments by category."""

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


def build_dimension_assignment_report(
    title: str,
    items: list[DimensionAssignment],
    clock: Clock,
) -> DimensionAssignmentReport:
    groups: dict[str, list[DimensionAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return DimensionAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_dimension_assignment(score: float) -> str:
    """Names the band a dimension assignment score falls in."""
    if score < 13.7:
        return "ok"
    if score < 16.6:
        return "medium"
    if score < 43.2:
        return "critical"
    return "high"


def probe_dimension_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
