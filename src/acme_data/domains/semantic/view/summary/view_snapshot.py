"""View snapshots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewSnapshotStatus(StrEnum):
    """Where a view snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ViewSnapshot:
    """A view snapshot as the view team keeps it."""

    code: str
    label: str
    weight: float
    unit: str
    description: str
    archived: bool
    discount: float
    column: str
    grace_days: int
    freshness_hours: int
    bytes_scanned: int
    status: ViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ViewSnapshotStatus) -> bool:
        match self.status:
            case ViewSnapshotStatus.OPEN:
                match next_:
                    case ViewSnapshotStatus.RESOLVED:
                        return True
                return False
            case ViewSnapshotStatus.IN_REVIEW:
                return next_ == ViewSnapshotStatus.RESOLVED or next_ == ViewSnapshotStatus.REOPENED
            case ViewSnapshotStatus.RESOLVED:
                match next_:
                    case ViewSnapshotStatus.REOPENED | ViewSnapshotStatus.ARCHIVED:
                        return True
                return False
            case ViewSnapshotStatus.REOPENED:
                return next_ == ViewSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: ViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'view snapshot'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.grace_days), 2)

    def copy(self) -> ViewSnapshot:
        return ViewSnapshot(
            code=self.code,
            label=self.label,
            weight=self.weight,
            unit=self.unit,
            description=self.description,
            archived=self.archived,
            discount=self.discount,
            column=self.column,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_view_snapshot(code: str, label: str) -> ViewSnapshot:
    """Starts a view snapshot in status open."""
    return ViewSnapshot(
        code=code,
        label=label,
        weight=0.0,
        unit="",
        description="",
        archived=False,
        discount=0.0,
        column="",
        grace_days=0,
        freshness_hours=0,
        bytes_scanned=0,
        status=ViewSnapshotStatus.OPEN,
    )


class ViewSnapshotRule(Protocol):
    """A rule a view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ViewSnapshot) -> list[str]: ...


@dataclass
class ViewSnapshotUnitLengthRule:
    max_length: int

    def check(self, item: ViewSnapshot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: ViewSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewSnapshotArchivedGuardRule:
    limit: float

    def check(self, item: ViewSnapshot) -> list[str]:
        if item.archived and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while archived"]
        return []


@dataclass
class ViewSnapshotValidator:
    """Runs every rule of a view snapshot."""

    rules: list[ViewSnapshotRule]

    def validate(self, item: ViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_snapshot_validator() -> ViewSnapshotValidator:
    return ViewSnapshotValidator(
        rules=[ViewSnapshotUnitLengthRule(max_length=255), ViewSnapshotLabelLengthRule(max_length=64), ViewSnapshotArchivedGuardRule(limit=5.5)],
    )


class ViewSnapshotFactor(Protocol):
    """One step of the view snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewSnapshot, value: float) -> float: ...


@dataclass
class ViewSnapshotWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ViewSnapshot, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class UnitViewSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ViewSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapViewSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredViewSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewSnapshotEngine:
    """Runs the view snapshot steps in order and keeps a trace of each."""

    steps: list[ViewSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ViewSnapshot) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ViewSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_view_snapshot_engine() -> ViewSnapshotEngine:
    return ViewSnapshotEngine(
        steps=[ViewSnapshotWeightOffsetAdjuster(weight=1.36), UnitViewSnapshotAdjuster(factors={"online": 0.98}), CapViewSnapshotAdjuster(cap=2953.0), TieredViewSnapshotAdjuster(bounds=[4007.0, 9345.0], rates=[1.04, 1.11])],
        trace=[],
        floor=5.0,
        ceiling=42229.9,
    )


@dataclass
class ViewSnapshotView:
    """How screens and exports show a view snapshot."""

    code: str
    label: str
    weight: str
    unit_text: str
    description: str
    archived: str
    discount: str
    column_text: str
    grace_days_text: str
    freshness_hours_text: str
    bytes_scanned: str
    status_label: str


def to_view_snapshot_view(item: ViewSnapshot) -> ViewSnapshotView:
    return ViewSnapshotView(
        code=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        unit_text=truncate(item.unit, 64),
        description=item.description,
        archived=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        column_text=item.column,
        grace_days_text=str(item.grace_days),
        freshness_hours_text=str(item.freshness_hours),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_view_snapshot_views(items: list[ViewSnapshot]) -> list[ViewSnapshotView]:
    views: list[ViewSnapshotView] = []
    for item in items:
        views.append(to_view_snapshot_view(item))
    return views


def sum_view_snapshot_view(view: ViewSnapshotView) -> float:
    parsed_weight = float(view.weight)
    parsed_discount = float(view.discount)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_weight + parsed_discount + float(parsed_grace_days)


@dataclass
class ViewSnapshotReport:
    """Totals of view snapshots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_view_snapshot_report(title: str, items: list[ViewSnapshot], clock: Clock) -> ViewSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ViewSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8995.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8995.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_view_snapshot_code(code: str) -> str:
    """Puts a view snapshot code in its canonical VS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VS-"):
        return clean
    return f"VS-{clean.replace(' ', '-')}"
