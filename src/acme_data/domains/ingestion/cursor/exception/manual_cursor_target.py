"""Manual cursor targets: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCursorTargetStatus(StrEnum):
    """Where a manual cursor target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualCursorTarget:
    """A manual cursor target as the cursor team keeps it."""

    code: str
    title: str
    region: str
    owner_team: str
    approved: bool
    cost: float
    partition: str
    maximum: float
    discount: float
    status: ManualCursorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCursorTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualCursorTargetStatus) -> bool:
        match self.status:
            case ManualCursorTargetStatus.DRAFT:
                match next_:
                    case ManualCursorTargetStatus.ACTIVE:
                        return True
                return False
            case ManualCursorTargetStatus.PENDING:
                return next_ == ManualCursorTargetStatus.SUSPENDED
            case ManualCursorTargetStatus.ACTIVE:
                return next_ == ManualCursorTargetStatus.SUSPENDED or next_ == ManualCursorTargetStatus.CLOSED
            case ManualCursorTargetStatus.SUSPENDED:
                return next_ == ManualCursorTargetStatus.CLOSED
        return False

    def move_to(self, next_: ManualCursorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cursor target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual cursor target'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.discount + self.maximum, 2)

    def copy(self) -> ManualCursorTarget:
        return ManualCursorTarget(
            code=self.code,
            title=self.title,
            region=self.region,
            owner_team=self.owner_team,
            approved=self.approved,
            cost=self.cost,
            partition=self.partition,
            maximum=self.maximum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_cursor_target(code: str, title: str) -> ManualCursorTarget:
    """Starts a manual cursor target in status draft."""
    return ManualCursorTarget(
        code=code,
        title=title,
        region="",
        owner_team="",
        approved=False,
        cost=0.0,
        partition="",
        maximum=0.0,
        discount=0.0,
        status=ManualCursorTargetStatus.DRAFT,
    )


class ManualCursorTargetRule(Protocol):
    """A rule a manual cursor target must pass. Check returns its problems, or none."""

    def check(self, item: ManualCursorTarget) -> list[str]: ...


@dataclass
class ManualCursorTargetOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ManualCursorTarget) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorTargetRequiredRegionRule:
    message: str

    def check(self, item: ManualCursorTarget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorTargetRequiredTitleRule:
    message: str

    def check(self, item: ManualCursorTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCursorTargetRegionLengthRule:
    max_length: int

    def check(self, item: ManualCursorTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCursorTargetValidator:
    """Runs every rule of a manual cursor target."""

    rules: list[ManualCursorTargetRule]

    def validate(self, item: ManualCursorTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCursorTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCursorTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cursor_target_validator() -> ManualCursorTargetValidator:
    return ManualCursorTargetValidator(
        rules=[ManualCursorTargetOwnerTeamLengthRule(max_length=32), ManualCursorTargetRequiredRegionRule(message="manual cursor target needs an entry"), ManualCursorTargetRequiredTitleRule(message="manual cursor target needs a value"), ManualCursorTargetRegionLengthRule(max_length=1000)],
    )


class ManualCursorTargetModifier(Protocol):
    """One step of the manual cursor target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCursorTarget, value: float) -> float: ...


@dataclass
class FlaggedManualCursorTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCursorTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualCursorTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCursorTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualCursorTargetCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: ManualCursorTarget, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class ManualCursorTargetEngine:
    """Runs the manual cursor target steps in order and keeps a trace of each."""

    steps: list[ManualCursorTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualCursorTarget) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCursorTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_cursor_target_engine(flags: Registry) -> ManualCursorTargetEngine:
    return ManualCursorTargetEngine(
        steps=[FlaggedManualCursorTargetAdjuster(flags=flags, flag="manual-cursor-target-rolling", percent=0.5), MinimumManualCursorTargetAdjuster(minimum=33.2), ManualCursorTargetCostOffsetAdjuster(weight=0.74)],
        trace=[],
        floor=1.7,
        ceiling=43666.0,
    )


@dataclass
class ManualCursorTargetView:
    """How screens and exports show a manual cursor target."""

    code_text: str
    title: str
    region: str
    owner_team_text: str
    approved: str
    cost: str
    partition_text: str
    maximum: str
    discount: str
    status_label: str


def to_manual_cursor_target_view(item: ManualCursorTarget) -> ManualCursorTargetView:
    return ManualCursorTargetView(
        code_text=item.code,
        title=item.title,
        region=item.region,
        owner_team_text=item.owner_team,
        approved=f"{item.approved}",
        cost=format(item.cost, ".2f"),
        partition_text=truncate(item.partition, 40),
        maximum=format(item.maximum, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_cursor_target_views(items: list[ManualCursorTarget]) -> list[ManualCursorTargetView]:
    views: list[ManualCursorTargetView] = []
    for item in items:
        views.append(to_manual_cursor_target_view(item))
    return views


def sum_manual_cursor_target_view(view: ManualCursorTargetView) -> float:
    parsed_cost = float(view.cost)
    parsed_maximum = float(view.maximum)
    parsed_discount = float(view.discount)
    return parsed_cost + parsed_maximum + parsed_discount


@dataclass
class ManualCursorTargetReport:
    """Totals of manual cursor targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_manual_cursor_target_report(
    title: str,
    items: list[ManualCursorTarget],
    clock: Clock,
) -> ManualCursorTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualCursorTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_cursor_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_cursor_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
