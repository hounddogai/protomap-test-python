"""Global snapshot segments: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.slot.rolling_snapshot_tier import rolling_snapshot_tier_weight
from acme_data.domains.notebooks.snapshot.slot.strict_snapshot_rule import StrictSnapshotRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalSnapshotSegmentStatus(StrEnum):
    """Where a global snapshot segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalSnapshotSegment:
    """A global snapshot segment. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    label: str
    watermark: int
    column: str
    source: str
    status: GlobalSnapshotSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSnapshotSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalSnapshotSegmentStatus) -> bool:
        match self.status:
            case GlobalSnapshotSegmentStatus.IDLE:
                match next_:
                    case GlobalSnapshotSegmentStatus.WARMING:
                        return True
                return False
            case GlobalSnapshotSegmentStatus.WARMING:
                match next_:
                    case GlobalSnapshotSegmentStatus.READY:
                        return True
                return False
            case GlobalSnapshotSegmentStatus.READY:
                match next_:
                    case GlobalSnapshotSegmentStatus.STOPPED:
                        return True
                return False
            case GlobalSnapshotSegmentStatus.DRAINING:
                return next_ == GlobalSnapshotSegmentStatus.STOPPED
        return False

    def move_to(self, next_: GlobalSnapshotSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global snapshot segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global snapshot segment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.watermark) * float(self.freshness_hours), 2)

    def copy(self) -> GlobalSnapshotSegment:
        return GlobalSnapshotSegment(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            label=self.label,
            watermark=self.watermark,
            column=self.column,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_snapshot_segment(code: str, name: str) -> GlobalSnapshotSegment:
    """Starts a global snapshot segment in status idle."""
    return GlobalSnapshotSegment(
        code=code,
        name=name,
        freshness_hours=0,
        label="",
        watermark=0,
        column="",
        source="",
        status=GlobalSnapshotSegmentStatus.IDLE,
    )


class GlobalSnapshotSegmentRule(Protocol):
    """A rule a global snapshot segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSnapshotSegment) -> list[str]: ...


@dataclass
class GlobalSnapshotSegmentRequiredCodeRule:
    message: str

    def check(self, item: GlobalSnapshotSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSnapshotSegmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalSnapshotSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalSnapshotSegmentNameLengthRule:
    max_length: int

    def check(self, item: GlobalSnapshotSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSnapshotSegmentValidator:
    """Runs every rule of a global snapshot segment."""

    rules: list[GlobalSnapshotSegmentRule]

    def validate(self, item: GlobalSnapshotSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalSnapshotSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSnapshotSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_snapshot_segment_validator() -> GlobalSnapshotSegmentValidator:
    return GlobalSnapshotSegmentValidator(
        rules=[GlobalSnapshotSegmentRequiredCodeRule(message="global snapshot segment needs a value"), GlobalSnapshotSegmentCodePrefixRule(prefix="OPS"), GlobalSnapshotSegmentNameLengthRule(max_length=120)],
    )


class GlobalSnapshotSegmentStore(Protocol):
    """Keeps global snapshot segments by code."""

    def find(self, code: str) -> GlobalSnapshotSegment | None: ...

    def save(self, item: GlobalSnapshotSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSnapshotSegment]: ...


@dataclass
class MemoryGlobalSnapshotSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSnapshotSegment]
    order: list[str]

    def find(self, code: str) -> GlobalSnapshotSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSnapshotSegment) -> None:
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

    def list(self) -> list[GlobalSnapshotSegment]:
        out: list[GlobalSnapshotSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_snapshot_segment_store() -> GlobalSnapshotSegmentStore:
    return MemoryGlobalSnapshotSegmentStore(items={}, order=[])


@dataclass
class CachedGlobalSnapshotSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSnapshotSegmentStore
    entries: dict[str, GlobalSnapshotSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSnapshotSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSnapshotSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSnapshotSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSnapshotSegment]:
        return self.inner.list()


def new_cached_global_snapshot_segment_store(
    inner: MemoryGlobalSnapshotSegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalSnapshotSegmentStore:
    return CachedGlobalSnapshotSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSnapshotSegmentQuery:
    """Selects global snapshot segments. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSnapshotSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSnapshotSegment]) -> list[GlobalSnapshotSegment]:
        matched: list[GlobalSnapshotSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_snapshot_segments(
    store: GlobalSnapshotSegmentStore,
    query: GlobalSnapshotSegmentQuery,
) -> list[GlobalSnapshotSegment]:
    return query.apply(store.list())


class GlobalSnapshotSegmentModifier(Protocol):
    """One step of the global snapshot segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSnapshotSegment, value: float) -> float: ...


@dataclass
class TieredGlobalSnapshotSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalSnapshotSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalSnapshotSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalSnapshotSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalSnapshotSegmentFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: GlobalSnapshotSegment, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RoundingGlobalSnapshotSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalSnapshotSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalSnapshotSegmentEngine:
    """Runs the global snapshot segment steps in order and keeps a trace of each."""

    steps: list[GlobalSnapshotSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalSnapshotSegment) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalSnapshotSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_snapshot_segment_engine() -> GlobalSnapshotSegmentEngine:
    return GlobalSnapshotSegmentEngine(
        steps=[TieredGlobalSnapshotSegmentAdjuster(bounds=[2508.0, 9325.0, 9819.0], rates=[1.02, 1.03, 1.16]), MinimumGlobalSnapshotSegmentAdjuster(minimum=35.4), GlobalSnapshotSegmentFreshnessHoursOffsetAdjuster(weight=1.2), RoundingGlobalSnapshotSegmentAdjuster(step=0.1)],
        trace=[],
        floor=2.4,
        ceiling=16421.2,
    )


@dataclass
class GlobalSnapshotSegmentView:
    """How screens and exports show a global snapshot segment."""

    code_text: str
    name_text: str
    freshness_hours: str
    label: str
    watermark: str
    column_text: str
    source_text: str
    status_label: str


def to_global_snapshot_segment_view(item: GlobalSnapshotSegment) -> GlobalSnapshotSegmentView:
    return GlobalSnapshotSegmentView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        freshness_hours=str(item.freshness_hours),
        label=truncate(item.label, 120),
        watermark=str(item.watermark),
        column_text=item.column,
        source_text=truncate(item.source, 120),
        status_label=f"{item.status}".upper(),
    )


def to_global_snapshot_segment_views(items: list[GlobalSnapshotSegment]) -> list[GlobalSnapshotSegmentView]:
    views: list[GlobalSnapshotSegmentView] = []
    for item in items:
        views.append(to_global_snapshot_segment_view(item))
    return views


def sum_global_snapshot_segment_view(view: GlobalSnapshotSegmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_watermark = int(view.watermark)
    return float(parsed_freshness_hours) + float(parsed_watermark)


@dataclass
class GlobalSnapshotSegmentCoordinator:
    """Moves global snapshot segments through their life cycle and keeps a journal of what it did."""

    store: GlobalSnapshotSegmentStore
    validator: GlobalSnapshotSegmentValidator
    clock: Clock
    journal: list[str]
    engine: GlobalSnapshotSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global snapshot segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalSnapshotSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global snapshot segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalSnapshotSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global snapshot segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_snapshot_segment_coordinator(
    store: GlobalSnapshotSegmentStore,
    clock: Clock,
) -> GlobalSnapshotSegmentCoordinator:
    return GlobalSnapshotSegmentCoordinator(
        store=store,
        validator=default_global_snapshot_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_global_snapshot_segment_engine(),
    )


def global_snapshot_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def global_snapshot_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8957.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8957.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_snapshot_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-snapshot-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def global_snapshot_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_snapshot_rules_for_segment(items: list[StrictSnapshotRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_snapshot_segments_from_rule(items: list[StrictSnapshotRule]) -> list[GlobalSnapshotSegment]:
    out: list[GlobalSnapshotSegment] = []
    for item in items:
        derived = new_global_snapshot_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_global_snapshot_segment(item: GlobalSnapshotSegment) -> float:
    return rolling_snapshot_tier_weight(7, True)
