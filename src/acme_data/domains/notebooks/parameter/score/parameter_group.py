"""Parameter groups: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterGroupStatus(StrEnum):
    """Where a parameter group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ParameterGroup:
    """A parameter group as the parameter team keeps it."""

    code: str
    name: str
    timezone: str
    checksum: str
    summary: str
    archived: bool
    region: str
    limit: int
    dataset_id: str
    unit: str
    status: ParameterGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ParameterGroupStatus) -> bool:
        match self.status:
            case ParameterGroupStatus.IDLE:
                match next_:
                    case ParameterGroupStatus.READY:
                        return True
                return False
            case ParameterGroupStatus.WARMING:
                return next_ == ParameterGroupStatus.STOPPED
            case ParameterGroupStatus.READY:
                return next_ == ParameterGroupStatus.DRAINING or next_ == ParameterGroupStatus.STOPPED
            case ParameterGroupStatus.DRAINING:
                return next_ == ParameterGroupStatus.STOPPED
        return False

    def move_to(self, next_: ParameterGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'parameter group'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ParameterGroup:
        return ParameterGroup(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            checksum=self.checksum,
            summary=self.summary,
            archived=self.archived,
            region=self.region,
            limit=self.limit,
            dataset_id=self.dataset_id,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_parameter_group(code: str, name: str) -> ParameterGroup:
    """Starts a parameter group in status idle."""
    return ParameterGroup(
        code=code,
        name=name,
        timezone="",
        checksum="",
        summary="",
        archived=False,
        region="",
        limit=0,
        dataset_id="",
        unit="",
        status=ParameterGroupStatus.IDLE,
    )


class ParameterGroupModifier(Protocol):
    """One step of the parameter group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterGroup, value: float) -> float: ...


@dataclass
class PercentParameterGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionParameterGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ParameterGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterGroupLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ParameterGroup, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class ParameterGroupEngine:
    """Runs the parameter group steps in order and keeps a trace of each."""

    steps: list[ParameterGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ParameterGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_parameter_group_engine() -> ParameterGroupEngine:
    return ParameterGroupEngine(
        steps=[PercentParameterGroupAdjuster(percent=1.2), TieredParameterGroupAdjuster(bounds=[2228.0, 2322.0, 2344.0, 3473.0], rates=[1.02, 0.84, 1.02, 1.08]), RegionParameterGroupAdjuster(factors={"south": 1.2, "retail": 0.83, "central": 1.31}), ParameterGroupLimitOffsetAdjuster(weight=0.82)],
        trace=[],
        floor=2.9,
        ceiling=4715.0,
    )


@dataclass
class ParameterGroupView:
    """How screens and exports show a parameter group."""

    code_text: str
    name: str
    timezone: str
    checksum_text: str
    summary: str
    archived: str
    region_text: str
    limit: str
    dataset_id: str
    unit: str
    status_label: str


def to_parameter_group_view(item: ParameterGroup) -> ParameterGroupView:
    return ParameterGroupView(
        code_text=item.code,
        name=item.name,
        timezone=item.timezone,
        checksum_text=truncate(item.checksum, 40),
        summary=item.summary,
        archived=f"{item.archived}",
        region_text=item.region,
        limit=str(item.limit),
        dataset_id=item.dataset_id,
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_group_views(items: list[ParameterGroup]) -> list[ParameterGroupView]:
    views: list[ParameterGroupView] = []
    for item in items:
        views.append(to_parameter_group_view(item))
    return views


def sum_parameter_group_view(view: ParameterGroupView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class ParameterGroupReport:
    """Totals of parameter groups by region."""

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


def build_parameter_group_report(title: str, items: list[ParameterGroup], clock: Clock) -> ParameterGroupReport:
    groups: dict[str, list[ParameterGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ParameterGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90251.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90251.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_parameter_group(score: float) -> str:
    """Names the band a parameter group score falls in."""
    if score < 19.0:
        return "minimal"
    if score < 25.7:
        return "elevated"
    if score < 38.9:
        return "high"
    if score < 98.9:
        return "medium"
    return "ok"


def parameter_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_parameter_group_code(code: str) -> str:
    """Puts a parameter group code in its canonical PG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PG-"):
        return clean
    return f"PG-{clean.replace(' ', '-')}"
