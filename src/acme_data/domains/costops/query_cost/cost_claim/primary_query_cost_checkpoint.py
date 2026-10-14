"""Primary query cost checkpoints: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryQueryCostCheckpointStatus(StrEnum):
    """Where a primary query cost checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryQueryCostCheckpoint:
    """A primary query cost checkpoint as the query cost team keeps it."""

    code: str
    label: str
    batch_size: int
    ceiling: float
    quantity: int
    region: str
    window_days: int
    threshold: float
    margin: float
    tags: list[str]
    status: PrimaryQueryCostCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostCheckpointStatus) -> bool:
        match self.status:
            case PrimaryQueryCostCheckpointStatus.PLANNED:
                return next_ == PrimaryQueryCostCheckpointStatus.SCHEDULED
            case PrimaryQueryCostCheckpointStatus.SCHEDULED:
                match next_:
                    case PrimaryQueryCostCheckpointStatus.COMPLETED:
                        return True
                return False
            case PrimaryQueryCostCheckpointStatus.IN_PROGRESS:
                match next_:
                    case PrimaryQueryCostCheckpointStatus.CANCELLED:
                        return True
                return False
            case PrimaryQueryCostCheckpointStatus.COMPLETED:
                return next_ == PrimaryQueryCostCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryQueryCostCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.quantity) - float(self.window_days), 2)

    def copy(self) -> PrimaryQueryCostCheckpoint:
        return PrimaryQueryCostCheckpoint(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            quantity=self.quantity,
            region=self.region,
            window_days=self.window_days,
            threshold=self.threshold,
            margin=self.margin,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_query_cost_checkpoint(code: str, label: str) -> PrimaryQueryCostCheckpoint:
    """Starts a primary query cost checkpoint in status planned."""
    return PrimaryQueryCostCheckpoint(
        code=code,
        label=label,
        batch_size=0,
        ceiling=0.0,
        quantity=0,
        region="",
        window_days=0,
        threshold=0.0,
        margin=0.0,
        tags=[],
        status=PrimaryQueryCostCheckpointStatus.PLANNED,
    )


class PrimaryQueryCostCheckpointRule(Protocol):
    """A rule a primary query cost checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]: ...


@dataclass
class PrimaryQueryCostCheckpointRequiredRegionRule:
    message: str

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostCheckpointRegionLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryCostCheckpointTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryQueryCostCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryCostCheckpointWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryCostCheckpointValidator:
    """Runs every rule of a primary query cost checkpoint."""

    rules: list[PrimaryQueryCostCheckpointRule]

    def validate(self, item: PrimaryQueryCostCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_checkpoint_validator() -> PrimaryQueryCostCheckpointValidator:
    return PrimaryQueryCostCheckpointValidator(
        rules=[PrimaryQueryCostCheckpointRequiredRegionRule(message="primary query cost checkpoint needs a value"), PrimaryQueryCostCheckpointRegionLengthRule(max_length=120), PrimaryQueryCostCheckpointTagsLimitRule(max_count=3600, banned=["primary"]), PrimaryQueryCostCheckpointQuantityRangeRule(min=64, max=3600), PrimaryQueryCostCheckpointWindowDaysRangeRule(min=64, max=3600)],
    )


class PrimaryQueryCostCheckpointFactor(Protocol):
    """One step of the primary query cost checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryCostCheckpoint, value: float) -> float: ...


@dataclass
class RegionPrimaryQueryCostCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PrimaryQueryCostCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryQueryCostCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryQueryCostCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryQueryCostCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryQueryCostCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryQueryCostCheckpointEngine:
    """Runs the primary query cost checkpoint steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryCostCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryQueryCostCheckpoint) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PrimaryQueryCostCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_query_cost_checkpoint_engine(flags: Registry) -> PrimaryQueryCostCheckpointEngine:
    return PrimaryQueryCostCheckpointEngine(
        steps=[RegionPrimaryQueryCostCheckpointAdjuster(factors={"online": 1.12, "north": 0.72, "central": 1.13}), PercentPrimaryQueryCostCheckpointAdjuster(percent=-17.1), FlaggedPrimaryQueryCostCheckpointAdjuster(flags=flags, flag="primary-query-cost-checkpoint-weighted", percent=7.8)],
        trace=[],
        floor=3.7,
        ceiling=30766.4,
    )


@dataclass
class PrimaryQueryCostCheckpointView:
    """How screens and exports show a primary query cost checkpoint."""

    code: str
    label: str
    batch_size: str
    ceiling: str
    quantity: str
    region: str
    window_days: str
    threshold: str
    margin: str
    status_label: str


def to_primary_query_cost_checkpoint_view(item: PrimaryQueryCostCheckpoint) -> PrimaryQueryCostCheckpointView:
    return PrimaryQueryCostCheckpointView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 40),
        batch_size=str(item.batch_size),
        ceiling=format(item.ceiling, ".2f"),
        quantity=str(item.quantity),
        region=item.region,
        window_days=str(item.window_days),
        threshold=format(item.threshold, ".2f"),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_query_cost_checkpoint_views(
    items: list[PrimaryQueryCostCheckpoint],
) -> list[PrimaryQueryCostCheckpointView]:
    views: list[PrimaryQueryCostCheckpointView] = []
    for item in items:
        views.append(to_primary_query_cost_checkpoint_view(item))
    return views


def sum_primary_query_cost_checkpoint_view(view: PrimaryQueryCostCheckpointView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_ceiling = float(view.ceiling)
    parsed_quantity = int(view.quantity)
    return float(parsed_batch_size) + parsed_ceiling + float(parsed_quantity)


@dataclass
class PrimaryQueryCostCheckpointReport:
    """Totals of primary query cost checkpoints by region."""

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


def build_primary_query_cost_checkpoint_report(
    title: str,
    items: list[PrimaryQueryCostCheckpoint],
    clock: Clock,
) -> PrimaryQueryCostCheckpointReport:
    groups: dict[str, list[PrimaryQueryCostCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryCostCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PrimaryQueryCostCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_query_cost_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def primary_query_cost_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19146.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19146.0:
            break
        spent += amount
        accepted += 1
    return accepted
