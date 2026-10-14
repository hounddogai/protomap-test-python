"""Weighted rollback schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedRollbackScheduleStatus(StrEnum):
    """Where a weighted rollback schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedRollbackSchedule:
    """One weighted rollback schedule, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    created_at: int
    rate: float
    owner_id: str
    partition: str
    quantity: int
    discount: float
    status: WeightedRollbackScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRollbackScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedRollbackScheduleStatus) -> bool:
        match self.status:
            case WeightedRollbackScheduleStatus.NEW:
                return next_ == WeightedRollbackScheduleStatus.RUNNING
            case WeightedRollbackScheduleStatus.QUEUED:
                return next_ == WeightedRollbackScheduleStatus.RUNNING
            case WeightedRollbackScheduleStatus.RUNNING:
                return next_ == WeightedRollbackScheduleStatus.DONE or next_ == WeightedRollbackScheduleStatus.FAILED
            case WeightedRollbackScheduleStatus.DONE:
                match next_:
                    case WeightedRollbackScheduleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRollbackScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rollback schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted rollback schedule'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.rate - float(self.quantity), 2)

    def copy(self) -> WeightedRollbackSchedule:
        return WeightedRollbackSchedule(
            code=self.code,
            label=self.label,
            region=self.region,
            created_at=self.created_at,
            rate=self.rate,
            owner_id=self.owner_id,
            partition=self.partition,
            quantity=self.quantity,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_rollback_schedule(code: str, label: str) -> WeightedRollbackSchedule:
    """Starts a weighted rollback schedule in status new."""
    return WeightedRollbackSchedule(
        code=code,
        label=label,
        region="",
        created_at=0,
        rate=0.0,
        owner_id="",
        partition="",
        quantity=0,
        discount=0.0,
        status=WeightedRollbackScheduleStatus.NEW,
    )


class WeightedRollbackScheduleRule(Protocol):
    """A rule a weighted rollback schedule must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRollbackSchedule) -> list[str]: ...


@dataclass
class WeightedRollbackScheduleRequiredLabelRule:
    message: str

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRollbackScheduleLabelLengthRule:
    max_length: int

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedRollbackScheduleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class WeightedRollbackScheduleRequiredOwnerIdRule:
    message: str

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRollbackScheduleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class WeightedRollbackScheduleAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: WeightedRollbackSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is missing"]
        return []


@dataclass
class WeightedRollbackScheduleValidator:
    """Runs every rule of a weighted rollback schedule."""

    rules: list[WeightedRollbackScheduleRule]

    def validate(self, item: WeightedRollbackSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedRollbackSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRollbackSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rollback_schedule_validator() -> WeightedRollbackScheduleValidator:
    return WeightedRollbackScheduleValidator(
        rules=[WeightedRollbackScheduleRequiredLabelRule(message="weighted rollback schedule needs an entry"), WeightedRollbackScheduleLabelLengthRule(max_length=3600), WeightedRollbackScheduleCreatedAtRangeRule(min=3600, max=86400), WeightedRollbackScheduleRequiredOwnerIdRule(message="weighted rollback schedule needs this field"), WeightedRollbackScheduleDiscountRangeRule(min=1.6, max=4681.9), WeightedRollbackScheduleAllowedOwnerIdRule(allowed=[])],
    )


class WeightedRollbackScheduleFactor(Protocol):
    """One step of the weighted rollback schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRollbackSchedule, value: float) -> float: ...


@dataclass
class TieredWeightedRollbackScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedRollbackSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedRollbackScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRollbackSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedRollbackScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRollbackSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedRollbackScheduleEngine:
    """Runs the weighted rollback schedule steps in order and keeps a trace of each."""

    steps: list[WeightedRollbackScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedRollbackSchedule) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[WeightedRollbackSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_rollback_schedule_engine(flags: Registry) -> WeightedRollbackScheduleEngine:
    return WeightedRollbackScheduleEngine(
        steps=[TieredWeightedRollbackScheduleAdjuster(bounds=[1249.0, 6624.0, 9374.0], rates=[1.18, 1.18, 0.85]), FlaggedWeightedRollbackScheduleAdjuster(flags=flags, flag="weighted-rollback-schedule-capped", percent=7.3), MinimumWeightedRollbackScheduleAdjuster(minimum=20.3)],
        trace=[],
        floor=1.1,
        ceiling=84946.9,
    )


@dataclass
class WeightedRollbackScheduleView:
    """How screens and exports show a weighted rollback schedule."""

    code: str
    label: str
    region_text: str
    created_at: str
    rate: str
    owner_id: str
    partition: str
    quantity: str
    discount_text: str
    status_label: str


def to_weighted_rollback_schedule_view(item: WeightedRollbackSchedule) -> WeightedRollbackScheduleView:
    return WeightedRollbackScheduleView(
        code=item.code,
        label=item.label,
        region_text=truncate(item.region, 80),
        created_at=str(item.created_at),
        rate=format(item.rate, ".2f"),
        owner_id=item.owner_id,
        partition=item.partition,
        quantity=str(item.quantity),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_rollback_schedule_views(
    items: list[WeightedRollbackSchedule],
) -> list[WeightedRollbackScheduleView]:
    views: list[WeightedRollbackScheduleView] = []
    for item in items:
        views.append(to_weighted_rollback_schedule_view(item))
    return views


def sum_weighted_rollback_schedule_view(view: WeightedRollbackScheduleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_rate = float(view.rate)
    parsed_quantity = int(view.quantity)
    return float(parsed_created_at) + parsed_rate + float(parsed_quantity)


@dataclass
class WeightedRollbackScheduleReport:
    """Totals of weighted rollback schedules by region."""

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


def build_weighted_rollback_schedule_report(
    title: str,
    items: list[WeightedRollbackSchedule],
    clock: Clock,
) -> WeightedRollbackScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedRollbackScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_rollback_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-rollback-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_rollback_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_rollback_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_weighted_rollback_schedule_code(code: str) -> str:
    """Puts a weighted rollback schedule code in its canonical WRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WRS-"):
        return clean
    return f"WRS-{clean.replace(' ', '-')}"
