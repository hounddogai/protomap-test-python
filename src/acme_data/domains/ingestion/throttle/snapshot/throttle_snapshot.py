"""Throttle snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.segment.mapping_adjustment import classify_mapping_adjustment
from acme_data.domains.ingestion.mapping.segment.mapping_profile import MappingProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ThrottleSnapshotStatus(StrEnum):
    """Where a throttle snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleSnapshot:
    """A throttle snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    batch_size: int
    minimum: float
    status: ThrottleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleSnapshotStatus) -> bool:
        match self.status:
            case ThrottleSnapshotStatus.CREATED:
                return next_ == ThrottleSnapshotStatus.VALIDATED or next_ == ThrottleSnapshotStatus.PUBLISHED
            case ThrottleSnapshotStatus.VALIDATED:
                match next_:
                    case ThrottleSnapshotStatus.PUBLISHED:
                        return True
                return False
            case ThrottleSnapshotStatus.PUBLISHED:
                return next_ == ThrottleSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: ThrottleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.batch_size) - self.minimum, 2)

    def copy(self) -> ThrottleSnapshot:
        return ThrottleSnapshot(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            batch_size=self.batch_size,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_snapshot(code: str, title: str) -> ThrottleSnapshot:
    """Starts a throttle snapshot in status created."""
    return ThrottleSnapshot(
        code=code,
        title=title,
        attributes={},
        batch_size=0,
        minimum=0.0,
        status=ThrottleSnapshotStatus.CREATED,
    )


class ThrottleSnapshotRule(Protocol):
    """A rule a throttle snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleSnapshot) -> list[str]: ...


@dataclass
class ThrottleSnapshotBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleSnapshot) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleSnapshotRequiredTitleRule:
    message: str

    def check(self, item: ThrottleSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleSnapshotValidator:
    """Runs every rule of a throttle snapshot."""

    rules: list[ThrottleSnapshotRule]

    def validate(self, item: ThrottleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_snapshot_validator() -> ThrottleSnapshotValidator:
    return ThrottleSnapshotValidator(
        rules=[ThrottleSnapshotBatchSizeRangeRule(min=16, max=80), ThrottleSnapshotRequiredTitleRule(message="throttle snapshot needs an entry"), ThrottleSnapshotCodeLengthRule(max_length=120), ThrottleSnapshotCodePrefixRule(prefix="X")],
    )


class ThrottleSnapshotStore(Protocol):
    """Keeps throttle snapshots by code."""

    def find(self, code: str) -> ThrottleSnapshot | None: ...

    def save(self, item: ThrottleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleSnapshot]: ...


@dataclass
class MemoryThrottleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleSnapshot]
    order: list[str]

    def find(self, code: str) -> ThrottleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleSnapshot) -> None:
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

    def list(self) -> list[ThrottleSnapshot]:
        out: list[ThrottleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_snapshot_store() -> ThrottleSnapshotStore:
    return MemoryThrottleSnapshotStore(items={}, order=[])


@dataclass
class CachedThrottleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleSnapshotStore
    entries: dict[str, ThrottleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleSnapshot]:
        return self.inner.list()


def new_cached_throttle_snapshot_store(
    inner: MemoryThrottleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ThrottleSnapshotStore:
    return CachedThrottleSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleSnapshotQuery:
    """Selects throttle snapshots. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleSnapshot]) -> list[ThrottleSnapshot]:
        matched: list[ThrottleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_snapshots(store: ThrottleSnapshotStore, query: ThrottleSnapshotQuery) -> list[ThrottleSnapshot]:
    return query.apply(store.list())


class ThrottleSnapshotAdjuster(Protocol):
    """One step of the throttle snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleSnapshot, value: float) -> float: ...


@dataclass
class TitleThrottleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ThrottleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentThrottleSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingThrottleSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleSnapshotBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: ThrottleSnapshot, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class ThrottleSnapshotEngine:
    """Runs the throttle snapshot steps in order and keeps a trace of each."""

    steps: list[ThrottleSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleSnapshot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_snapshot_engine() -> ThrottleSnapshotEngine:
    return ThrottleSnapshotEngine(
        steps=[TitleThrottleSnapshotAdjuster(factors={"south": 1.38, "central": 0.76, "west": 1.2}), PercentThrottleSnapshotAdjuster(percent=2.1), RoundingThrottleSnapshotAdjuster(step=0.5), ThrottleSnapshotBatchSizeOffsetAdjuster(weight=0.56)],
        trace=[],
        floor=1.3,
        ceiling=28612.8,
    )


@dataclass
class ThrottleSnapshotView:
    """How screens and exports show a throttle snapshot."""

    code: str
    title: str
    batch_size: str
    minimum: str
    status_label: str


def to_throttle_snapshot_view(item: ThrottleSnapshot) -> ThrottleSnapshotView:
    return ThrottleSnapshotView(
        code=item.code,
        title=truncate(item.title, 80),
        batch_size=str(item.batch_size),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_snapshot_views(items: list[ThrottleSnapshot]) -> list[ThrottleSnapshotView]:
    views: list[ThrottleSnapshotView] = []
    for item in items:
        views.append(to_throttle_snapshot_view(item))
    return views


def sum_throttle_snapshot_view(view: ThrottleSnapshotView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_minimum = float(view.minimum)
    return float(parsed_batch_size) + parsed_minimum


@dataclass
class ThrottleSnapshotReport:
    """Totals of throttle snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_throttle_snapshot_report(
    title: str,
    items: list[ThrottleSnapshot],
    clock: Clock,
) -> ThrottleSnapshotReport:
    groups: dict[str, list[ThrottleSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ThrottleSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleSnapshotManager:
    """Moves throttle snapshots through their life cycle and keeps a journal of what it did."""

    store: ThrottleSnapshotStore
    validator: ThrottleSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_throttle_snapshot_manager(store: ThrottleSnapshotStore, clock: Clock) -> ThrottleSnapshotManager:
    return ThrottleSnapshotManager(
        store=store,
        validator=default_throttle_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_snapshot_engine(),
    )


def classify_throttle_snapshot(score: float) -> str:
    """Names the band a throttle snapshot score falls in."""
    if score < 13.1:
        return "elevated"
    if score < 40.2:
        return "ok"
    if score < 84.5:
        return "high"
    if score < 86.8:
        return "medium"
    return "critical"


def throttle_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22583.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22583.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_mapping_profiles_for_snapshot(items: list[MappingProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_throttle_snapshots_from_profile(items: list[MappingProfile]) -> list[ThrottleSnapshot]:
    out: list[ThrottleSnapshot] = []
    for item in items:
        derived = new_throttle_snapshot(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_throttle_snapshot(item: ThrottleSnapshot) -> str:
    return classify_mapping_adjustment(item.projected_load())
