"""Chargeback checkpoints: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackCheckpointStatus(StrEnum):
    """Where a chargeback checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackCheckpoint:
    """One chargeback checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    priority: int
    quantity: int
    tags: list[str]
    archived: bool
    cost: float
    owner_team: str
    external_ref: str
    status: ChargebackCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackCheckpointStatus) -> bool:
        match self.status:
            case ChargebackCheckpointStatus.PLANNED:
                return next_ == ChargebackCheckpointStatus.COMPLETED
            case ChargebackCheckpointStatus.SCHEDULED:
                match next_:
                    case ChargebackCheckpointStatus.IN_PROGRESS | ChargebackCheckpointStatus.CANCELLED:
                        return True
                return False
            case ChargebackCheckpointStatus.IN_PROGRESS:
                return next_ == ChargebackCheckpointStatus.COMPLETED or next_ == ChargebackCheckpointStatus.CANCELLED
            case ChargebackCheckpointStatus.COMPLETED:
                return next_ == ChargebackCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: ChargebackCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'chargeback checkpoint'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.cost * float(self.quantity), 2)

    def copy(self) -> ChargebackCheckpoint:
        return ChargebackCheckpoint(
            code=self.code,
            name=self.name,
            weight=self.weight,
            priority=self.priority,
            quantity=self.quantity,
            tags=self.tags,
            archived=self.archived,
            cost=self.cost,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_chargeback_checkpoint(code: str, name: str) -> ChargebackCheckpoint:
    """Starts a chargeback checkpoint in status planned."""
    return ChargebackCheckpoint(
        code=code,
        name=name,
        weight=0.0,
        priority=0,
        quantity=0,
        tags=[],
        archived=False,
        cost=0.0,
        owner_team="",
        external_ref="",
        status=ChargebackCheckpointStatus.PLANNED,
    )


class ChargebackCheckpointRule(Protocol):
    """A rule a chargeback checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackCheckpoint) -> list[str]: ...


@dataclass
class ChargebackCheckpointPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackCheckpoint) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ChargebackCheckpointRequiredNameRule:
    message: str

    def check(self, item: ChargebackCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackCheckpointRequiredCodeRule:
    message: str

    def check(self, item: ChargebackCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackCheckpointValidator:
    """Runs every rule of a chargeback checkpoint."""

    rules: list[ChargebackCheckpointRule]

    def validate(self, item: ChargebackCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_checkpoint_validator() -> ChargebackCheckpointValidator:
    return ChargebackCheckpointValidator(
        rules=[ChargebackCheckpointPriorityRangeRule(min=16, max=86400), ChargebackCheckpointRequiredNameRule(message="chargeback checkpoint needs a value"), ChargebackCheckpointRequiredCodeRule(message="chargeback checkpoint needs this field")],
    )


class ChargebackCheckpointStep(Protocol):
    """One step of the chargeback checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackCheckpoint, value: float) -> float: ...


@dataclass
class MinimumChargebackCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapChargebackCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamChargebackCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ChargebackCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackCheckpointEngine:
    """Runs the chargeback checkpoint steps in order and keeps a trace of each."""

    steps: list[ChargebackCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ChargebackCheckpoint) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_chargeback_checkpoint_engine() -> ChargebackCheckpointEngine:
    return ChargebackCheckpointEngine(
        steps=[MinimumChargebackCheckpointAdjuster(minimum=44.8), CapChargebackCheckpointAdjuster(cap=5710.0), OwnerTeamChargebackCheckpointAdjuster(factors={"north": 1.04, "central": 0.76, "south": 1.0})],
        trace=[],
        floor=2.9,
        ceiling=75876.4,
    )


@dataclass
class ChargebackCheckpointView:
    """How screens and exports show a chargeback checkpoint."""

    code: str
    name: str
    weight: str
    priority: str
    quantity: str
    archived_text: str
    cost_text: str
    owner_team_text: str
    external_ref: str
    status_label: str


def to_chargeback_checkpoint_view(item: ChargebackCheckpoint) -> ChargebackCheckpointView:
    return ChargebackCheckpointView(
        code=truncate(item.code, 64),
        name=item.name,
        weight=format(item.weight, ".2f"),
        priority=str(item.priority),
        quantity=str(item.quantity),
        archived_text=f"{item.archived}",
        cost_text=format(item.cost, ".2f"),
        owner_team_text=item.owner_team,
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_checkpoint_views(items: list[ChargebackCheckpoint]) -> list[ChargebackCheckpointView]:
    views: list[ChargebackCheckpointView] = []
    for item in items:
        views.append(to_chargeback_checkpoint_view(item))
    return views


def sum_chargeback_checkpoint_view(view: ChargebackCheckpointView) -> float:
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity)
    return parsed_weight + float(parsed_priority) + float(parsed_quantity)


@dataclass
class ChargebackCheckpointReport:
    """Totals of chargeback checkpoints by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_chargeback_checkpoint_report(
    title: str,
    items: list[ChargebackCheckpoint],
    clock: Clock,
) -> ChargebackCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def chargeback_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_chargeback_checkpoint(score: float) -> str:
    """Names the band a chargeback checkpoint score falls in."""
    if score < 13.8:
        return "minimal"
    if score < 34.5:
        return "high"
    return "ok"


def chargeback_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def chargeback_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71077.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71077.0:
            break
        spent += amount
        accepted += 1
    return accepted
