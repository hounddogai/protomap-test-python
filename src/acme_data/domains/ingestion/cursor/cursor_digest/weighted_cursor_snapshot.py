"""Weighted cursor snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCursorSnapshotStatus(StrEnum):
    """Where a weighted cursor snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedCursorSnapshot:
    """One weighted cursor snapshot, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    maximum: float
    channel: str
    grace_days: int
    status: WeightedCursorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorSnapshotStatus) -> bool:
        match self.status:
            case WeightedCursorSnapshotStatus.REQUESTED:
                match next_:
                    case WeightedCursorSnapshotStatus.GRANTED | WeightedCursorSnapshotStatus.EXPIRED:
                        return True
                return False
            case WeightedCursorSnapshotStatus.GRANTED:
                return next_ == WeightedCursorSnapshotStatus.EXPIRED
            case WeightedCursorSnapshotStatus.REVOKED:
                return next_ == WeightedCursorSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedCursorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.maximum + float(self.grace_days), 2)

    def copy(self) -> WeightedCursorSnapshot:
        return WeightedCursorSnapshot(
            code=self.code,
            title=self.title,
            region=self.region,
            maximum=self.maximum,
            channel=self.channel,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_weighted_cursor_snapshot(code: str, title: str) -> WeightedCursorSnapshot:
    """Starts a weighted cursor snapshot in status requested."""
    return WeightedCursorSnapshot(
        code=code,
        title=title,
        region="",
        maximum=0.0,
        channel="",
        grace_days=0,
        status=WeightedCursorSnapshotStatus.REQUESTED,
    )


class WeightedCursorSnapshotRule(Protocol):
    """A rule a weighted cursor snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCursorSnapshot) -> list[str]: ...


@dataclass
class WeightedCursorSnapshotChannelLengthRule:
    max_length: int

    def check(self, item: WeightedCursorSnapshot) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorSnapshotRegionLengthRule:
    max_length: int

    def check(self, item: WeightedCursorSnapshot) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCursorSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCursorSnapshotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCursorSnapshot) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCursorSnapshotValidator:
    """Runs every rule of a weighted cursor snapshot."""

    rules: list[WeightedCursorSnapshotRule]

    def validate(self, item: WeightedCursorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCursorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCursorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cursor_snapshot_validator() -> WeightedCursorSnapshotValidator:
    return WeightedCursorSnapshotValidator(
        rules=[WeightedCursorSnapshotChannelLengthRule(max_length=1000), WeightedCursorSnapshotRegionLengthRule(max_length=3600), WeightedCursorSnapshotCodeLengthRule(max_length=16), WeightedCursorSnapshotGraceDaysRangeRule(min=16, max=80)],
    )


class WeightedCursorSnapshotStore(Protocol):
    """Keeps weighted cursor snapshots by code."""

    def find(self, code: str) -> WeightedCursorSnapshot | None: ...

    def save(self, item: WeightedCursorSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorSnapshot]: ...


@dataclass
class MemoryWeightedCursorSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorSnapshot]
    order: list[str]

    def find(self, code: str) -> WeightedCursorSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorSnapshot) -> None:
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

    def list(self) -> list[WeightedCursorSnapshot]:
        out: list[WeightedCursorSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_snapshot_store() -> WeightedCursorSnapshotStore:
    return MemoryWeightedCursorSnapshotStore(items={}, order=[])


@dataclass
class CachedWeightedCursorSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorSnapshotStore
    entries: dict[str, WeightedCursorSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorSnapshot]:
        return self.inner.list()


def new_cached_weighted_cursor_snapshot_store(
    inner: MemoryWeightedCursorSnapshotStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorSnapshotStore:
    return CachedWeightedCursorSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorSnapshotQuery:
    """Selects weighted cursor snapshots. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorSnapshot]) -> list[WeightedCursorSnapshot]:
        matched: list[WeightedCursorSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_snapshots(
    store: WeightedCursorSnapshotStore,
    query: WeightedCursorSnapshotQuery,
) -> list[WeightedCursorSnapshot]:
    return query.apply(store.list())


class WeightedCursorSnapshotAdjuster(Protocol):
    """One step of the weighted cursor snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCursorSnapshot, value: float) -> float: ...


@dataclass
class RoundingWeightedCursorSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCursorSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedCursorSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCursorSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionWeightedCursorSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: WeightedCursorSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedCursorSnapshotMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: WeightedCursorSnapshot, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class WeightedCursorSnapshotEngine:
    """Runs the weighted cursor snapshot steps in order and keeps a trace of each."""

    steps: list[WeightedCursorSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedCursorSnapshot) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedCursorSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_cursor_snapshot_engine() -> WeightedCursorSnapshotEngine:
    return WeightedCursorSnapshotEngine(
        steps=[RoundingWeightedCursorSnapshotAdjuster(step=0.1), CapWeightedCursorSnapshotAdjuster(cap=23231.0), RegionWeightedCursorSnapshotAdjuster(factors={"online": 0.9}), WeightedCursorSnapshotMaximumOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=3.0,
        ceiling=76991.9,
    )


@dataclass
class WeightedCursorSnapshotView:
    """How screens and exports show a weighted cursor snapshot."""

    code: str
    title: str
    region_text: str
    maximum_text: str
    channel: str
    grace_days_text: str
    status_label: str


def to_weighted_cursor_snapshot_view(item: WeightedCursorSnapshot) -> WeightedCursorSnapshotView:
    return WeightedCursorSnapshotView(
        code=item.code,
        title=truncate(item.title, 120),
        region_text=truncate(item.region, 40),
        maximum_text=format(item.maximum, ".2f"),
        channel=truncate(item.channel, 40),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cursor_snapshot_views(items: list[WeightedCursorSnapshot]) -> list[WeightedCursorSnapshotView]:
    views: list[WeightedCursorSnapshotView] = []
    for item in items:
        views.append(to_weighted_cursor_snapshot_view(item))
    return views


def sum_weighted_cursor_snapshot_view(view: WeightedCursorSnapshotView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_maximum + float(parsed_grace_days)


@dataclass
class WeightedCursorSnapshotReport:
    """Totals of weighted cursor snapshots by region."""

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


def build_weighted_cursor_snapshot_report(
    title: str,
    items: list[WeightedCursorSnapshot],
    clock: Clock,
) -> WeightedCursorSnapshotReport:
    groups: dict[str, list[WeightedCursorSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedCursorSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return WeightedCursorSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCursorSnapshotManager:
    """Moves weighted cursor snapshots through their life cycle and keeps a journal of what it did."""

    store: WeightedCursorSnapshotStore
    validator: WeightedCursorSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCursorSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCursorSnapshotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCursorSnapshotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cursor snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cursor_snapshot_manager(
    store: WeightedCursorSnapshotStore,
    clock: Clock,
) -> WeightedCursorSnapshotManager:
    return WeightedCursorSnapshotManager(
        store=store,
        validator=default_weighted_cursor_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_cursor_snapshot_engine(),
    )


def classify_weighted_cursor_snapshot(score: float) -> str:
    """Names the band a weighted cursor snapshot score falls in."""
    if score < 32.3:
        return "elevated"
    if score < 40.3:
        return "critical"
    if score < 46.5:
        return "ok"
    if score < 64.9:
        return "minimal"
    return "watch"


def weighted_cursor_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_cursor_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_cursor_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
