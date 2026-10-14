"""Seasonal schedule snapshots: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_group.strict_cell_run_budget import (
    StrictCellRunBudget,
    normalize_strict_cell_run_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalScheduleSnapshotStatus(StrEnum):
    """Where a seasonal schedule snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalScheduleSnapshot:
    """A seasonal schedule snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    column: str
    phone: str
    partition: str
    channel: str
    model_id: str
    score: float
    status: SeasonalScheduleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalScheduleSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalScheduleSnapshotStatus) -> bool:
        match self.status:
            case SeasonalScheduleSnapshotStatus.PLANNED:
                return next_ == SeasonalScheduleSnapshotStatus.IN_PROGRESS
            case SeasonalScheduleSnapshotStatus.SCHEDULED:
                return next_ == SeasonalScheduleSnapshotStatus.IN_PROGRESS or next_ == SeasonalScheduleSnapshotStatus.CANCELLED
            case SeasonalScheduleSnapshotStatus.IN_PROGRESS:
                match next_:
                    case SeasonalScheduleSnapshotStatus.COMPLETED | SeasonalScheduleSnapshotStatus.CANCELLED:
                        return True
                return False
            case SeasonalScheduleSnapshotStatus.COMPLETED:
                match next_:
                    case SeasonalScheduleSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalScheduleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schedule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> SeasonalScheduleSnapshot:
        return SeasonalScheduleSnapshot(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            column=self.column,
            phone=self.phone,
            partition=self.partition,
            channel=self.channel,
            model_id=self.model_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_schedule_snapshot(code: str, title: str) -> SeasonalScheduleSnapshot:
    """Starts a seasonal schedule snapshot in status planned."""
    return SeasonalScheduleSnapshot(
        code=code,
        title=title,
        job_id="",
        column="",
        phone="",
        partition="",
        channel="",
        model_id="",
        score=0.0,
        status=SeasonalScheduleSnapshotStatus.PLANNED,
    )


class SeasonalScheduleSnapshotRule(Protocol):
    """A rule a seasonal schedule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalScheduleSnapshot) -> list[str]: ...


@dataclass
class SeasonalScheduleSnapshotScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalScheduleSnapshot) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalScheduleSnapshotRequiredTitleRule:
    message: str

    def check(self, item: SeasonalScheduleSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalScheduleSnapshotAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: SeasonalScheduleSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is above maximum"]
        return []


@dataclass
class SeasonalScheduleSnapshotRequiredColumnRule:
    message: str

    def check(self, item: SeasonalScheduleSnapshot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalScheduleSnapshotValidator:
    """Runs every rule of a seasonal schedule snapshot."""

    rules: list[SeasonalScheduleSnapshotRule]

    def validate(self, item: SeasonalScheduleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalScheduleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalScheduleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schedule_snapshot_validator() -> SeasonalScheduleSnapshotValidator:
    return SeasonalScheduleSnapshotValidator(
        rules=[SeasonalScheduleSnapshotScoreRangeRule(min=8.9, max=4912.6), SeasonalScheduleSnapshotRequiredTitleRule(message="seasonal schedule snapshot needs an entry"), SeasonalScheduleSnapshotAllowedPhoneRule(allowed=[]), SeasonalScheduleSnapshotRequiredColumnRule(message="seasonal schedule snapshot needs a value")],
    )


class SeasonalScheduleSnapshotStore(Protocol):
    """Keeps seasonal schedule snapshots by code."""

    def find(self, code: str) -> SeasonalScheduleSnapshot | None: ...

    def save(self, item: SeasonalScheduleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalScheduleSnapshot]: ...


@dataclass
class MemorySeasonalScheduleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalScheduleSnapshot]
    order: list[str]

    def find(self, code: str) -> SeasonalScheduleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalScheduleSnapshot) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[SeasonalScheduleSnapshot]:
        out: list[SeasonalScheduleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_schedule_snapshot_store() -> SeasonalScheduleSnapshotStore:
    return MemorySeasonalScheduleSnapshotStore(items={}, order=[])


@dataclass
class CachedSeasonalScheduleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalScheduleSnapshotStore
    entries: dict[str, SeasonalScheduleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalScheduleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalScheduleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalScheduleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalScheduleSnapshot]:
        return self.inner.list()


def new_cached_seasonal_schedule_snapshot_store(
    inner: MemorySeasonalScheduleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalScheduleSnapshotStore:
    return CachedSeasonalScheduleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalScheduleSnapshotQuery:
    """Selects seasonal schedule snapshots. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalScheduleSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalScheduleSnapshot]) -> list[SeasonalScheduleSnapshot]:
        matched: list[SeasonalScheduleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_schedule_snapshots(
    store: SeasonalScheduleSnapshotStore,
    query: SeasonalScheduleSnapshotQuery,
) -> list[SeasonalScheduleSnapshot]:
    return query.apply(store.list())


class SeasonalScheduleSnapshotModifier(Protocol):
    """One step of the seasonal schedule snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float: ...


@dataclass
class FlaggedSeasonalScheduleSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelSeasonalScheduleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalScheduleSnapshotScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingSeasonalScheduleSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalScheduleSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalScheduleSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalScheduleSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalScheduleSnapshotEngine:
    """Runs the seasonal schedule snapshot steps in order and keeps a trace of each."""

    steps: list[SeasonalScheduleSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalScheduleSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalScheduleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_schedule_snapshot_engine(flags: Registry) -> SeasonalScheduleSnapshotEngine:
    return SeasonalScheduleSnapshotEngine(
        steps=[FlaggedSeasonalScheduleSnapshotAdjuster(flags=flags, flag="seasonal-schedule-snapshot-default", percent=-7.2), ChannelSeasonalScheduleSnapshotAdjuster(factors={"west": 0.84, "east": 0.89, "online": 0.93}), SeasonalScheduleSnapshotScoreOffsetAdjuster(weight=0.36), RoundingSeasonalScheduleSnapshotAdjuster(step=0.05), PercentSeasonalScheduleSnapshotAdjuster(percent=11.0), TieredSeasonalScheduleSnapshotAdjuster(bounds=[3172.0, 8299.0, 8725.0, 8981.0], rates=[0.95, 0.84, 1.16, 0.89])],
        trace=[],
        floor=1.9,
        ceiling=37386.4,
    )


@dataclass
class SeasonalScheduleSnapshotView:
    """How screens and exports show a seasonal schedule snapshot."""

    code: str
    title_text: str
    job_id: str
    column_text: str
    phone: str
    partition: str
    channel: str
    model_id: str
    score: str
    status_label: str


def to_seasonal_schedule_snapshot_view(item: SeasonalScheduleSnapshot) -> SeasonalScheduleSnapshotView:
    return SeasonalScheduleSnapshotView(
        code=item.code,
        title_text=truncate(item.title, 40),
        job_id=item.job_id,
        column_text=item.column,
        phone=truncate(item.phone, 80),
        partition=item.partition,
        channel=item.channel,
        model_id=item.model_id,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schedule_snapshot_views(
    items: list[SeasonalScheduleSnapshot],
) -> list[SeasonalScheduleSnapshotView]:
    views: list[SeasonalScheduleSnapshotView] = []
    for item in items:
        views.append(to_seasonal_schedule_snapshot_view(item))
    return views


def sum_seasonal_schedule_snapshot_view(view: SeasonalScheduleSnapshotView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class SeasonalScheduleSnapshotReport:
    """Totals of seasonal schedule snapshots by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_seasonal_schedule_snapshot_report(
    title: str,
    items: list[SeasonalScheduleSnapshot],
    clock: Clock,
) -> SeasonalScheduleSnapshotReport:
    groups: dict[str, list[SeasonalScheduleSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalScheduleSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalScheduleSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_schedule_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_schedule_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_schedule_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4550.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4550.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_cell_run_budgets_for_snapshot(items: list[StrictCellRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_seasonal_schedule_snapshots_from_budget(
    items: list[StrictCellRunBudget],
) -> list[SeasonalScheduleSnapshot]:
    out: list[SeasonalScheduleSnapshot] = []
    for item in items:
        derived = new_seasonal_schedule_snapshot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_seasonal_schedule_snapshot(item: SeasonalScheduleSnapshot) -> str:
    return normalize_strict_cell_run_budget_code(item.code)
