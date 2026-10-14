"""Tiered schedule snapshots: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.tier.batched_export_snapshot import BatchedExportSnapshot
from acme_data.domains.notebooks.export_item.tier.regional_export_group import normalize_regional_export_group_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredScheduleSnapshotStatus(StrEnum):
    """Where a tiered schedule snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredScheduleSnapshot:
    """A tiered schedule snapshot as the schedule team keeps it."""

    code: str
    label: str
    quantity: int
    threshold: float
    owner_team: str
    retries: int
    updated_at: int
    schema_version: int
    unit: str
    score: float
    ratio: float
    status: TieredScheduleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleSnapshotStatus) -> bool:
        match self.status:
            case TieredScheduleSnapshotStatus.PLANNED:
                return next_ == TieredScheduleSnapshotStatus.CANCELLED
            case TieredScheduleSnapshotStatus.SCHEDULED:
                match next_:
                    case TieredScheduleSnapshotStatus.IN_PROGRESS | TieredScheduleSnapshotStatus.CANCELLED:
                        return True
                return False
            case TieredScheduleSnapshotStatus.IN_PROGRESS:
                return next_ == TieredScheduleSnapshotStatus.COMPLETED or next_ == TieredScheduleSnapshotStatus.CANCELLED
            case TieredScheduleSnapshotStatus.COMPLETED:
                return next_ == TieredScheduleSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: TieredScheduleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.retries) * float(self.schema_version), 2)

    def copy(self) -> TieredScheduleSnapshot:
        return TieredScheduleSnapshot(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            threshold=self.threshold,
            owner_team=self.owner_team,
            retries=self.retries,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            unit=self.unit,
            score=self.score,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_schedule_snapshot(code: str, label: str) -> TieredScheduleSnapshot:
    """Starts a tiered schedule snapshot in status planned."""
    return TieredScheduleSnapshot(
        code=code,
        label=label,
        quantity=0,
        threshold=0.0,
        owner_team="",
        retries=0,
        updated_at=0,
        schema_version=0,
        unit="",
        score=0.0,
        ratio=0.0,
        status=TieredScheduleSnapshotStatus.PLANNED,
    )


class TieredScheduleSnapshotRule(Protocol):
    """A rule a tiered schedule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleSnapshot) -> list[str]: ...


@dataclass
class TieredScheduleSnapshotUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TieredScheduleSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleSnapshotRequiredLabelRule:
    message: str

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleSnapshotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredScheduleSnapshotUnitLengthRule:
    max_length: int

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleSnapshotRequiredUnitRule:
    message: str

    def check(self, item: TieredScheduleSnapshot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleSnapshotValidator:
    """Runs every rule of a tiered schedule snapshot."""

    rules: list[TieredScheduleSnapshotRule]

    def validate(self, item: TieredScheduleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredScheduleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_snapshot_validator() -> TieredScheduleSnapshotValidator:
    return TieredScheduleSnapshotValidator(
        rules=[TieredScheduleSnapshotUpdatedAtRangeRule(min=120, max=3600), TieredScheduleSnapshotCodeLengthRule(max_length=16), TieredScheduleSnapshotRequiredLabelRule(message="tiered schedule snapshot needs a value"), TieredScheduleSnapshotThresholdRangeRule(min=6.4, max=1120.3), TieredScheduleSnapshotUnitLengthRule(max_length=120), TieredScheduleSnapshotRequiredUnitRule(message="tiered schedule snapshot needs a value")],
    )


class TieredScheduleSnapshotStore(Protocol):
    """Keeps tiered schedule snapshots by code."""

    def find(self, code: str) -> TieredScheduleSnapshot | None: ...

    def save(self, item: TieredScheduleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredScheduleSnapshot]: ...


@dataclass
class MemoryTieredScheduleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredScheduleSnapshot]
    order: list[str]

    def find(self, code: str) -> TieredScheduleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredScheduleSnapshot) -> None:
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

    def list(self) -> list[TieredScheduleSnapshot]:
        out: list[TieredScheduleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schedule_snapshot_store() -> TieredScheduleSnapshotStore:
    return MemoryTieredScheduleSnapshotStore(items={}, order=[])


@dataclass
class CachedTieredScheduleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredScheduleSnapshotStore
    entries: dict[str, TieredScheduleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredScheduleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredScheduleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredScheduleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredScheduleSnapshot]:
        return self.inner.list()


def new_cached_tiered_schedule_snapshot_store(
    inner: MemoryTieredScheduleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> TieredScheduleSnapshotStore:
    return CachedTieredScheduleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredScheduleSnapshotQuery:
    """Selects tiered schedule snapshots. Empty fields match all."""

    owner_team: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredScheduleSnapshot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredScheduleSnapshot]) -> list[TieredScheduleSnapshot]:
        matched: list[TieredScheduleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schedule_snapshots(
    store: TieredScheduleSnapshotStore,
    query: TieredScheduleSnapshotQuery,
) -> list[TieredScheduleSnapshot]:
    return query.apply(store.list())


class TieredScheduleSnapshotFactor(Protocol):
    """One step of the tiered schedule snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float: ...


@dataclass
class OwnerTeamTieredScheduleSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredScheduleSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduleSnapshotScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumTieredScheduleSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredScheduleSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredScheduleSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredScheduleSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduleSnapshotEngine:
    """Runs the tiered schedule snapshot steps in order and keeps a trace of each."""

    steps: list[TieredScheduleSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredScheduleSnapshot) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[TieredScheduleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_schedule_snapshot_engine(flags: Registry) -> TieredScheduleSnapshotEngine:
    return TieredScheduleSnapshotEngine(
        steps=[OwnerTeamTieredScheduleSnapshotAdjuster(factors={"west": 1.24, "central": 0.79}), CapTieredScheduleSnapshotAdjuster(cap=45622.0), TieredScheduleSnapshotScoreOffsetAdjuster(weight=1.11), MinimumTieredScheduleSnapshotAdjuster(minimum=37.9), TieredTieredScheduleSnapshotAdjuster(bounds=[1480.0, 2825.0, 6207.0], rates=[1.04, 1.15, 1.01]), FlaggedTieredScheduleSnapshotAdjuster(flags=flags, flag="tiered-schedule-snapshot-rolling", percent=3.8)],
        trace=[],
        floor=0.2,
        ceiling=55499.1,
    )


@dataclass
class TieredScheduleSnapshotView:
    """How screens and exports show a tiered schedule snapshot."""

    code_text: str
    label: str
    quantity_text: str
    threshold: str
    owner_team: str
    retries: str
    updated_at_text: str
    schema_version: str
    unit: str
    score_text: str
    ratio: str
    status_label: str


def to_tiered_schedule_snapshot_view(item: TieredScheduleSnapshot) -> TieredScheduleSnapshotView:
    return TieredScheduleSnapshotView(
        code_text=item.code,
        label=item.label,
        quantity_text=str(item.quantity),
        threshold=format(item.threshold, ".2f"),
        owner_team=item.owner_team,
        retries=str(item.retries),
        updated_at_text=str(item.updated_at),
        schema_version=str(item.schema_version),
        unit=item.unit,
        score_text=format(item.score, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schedule_snapshot_views(items: list[TieredScheduleSnapshot]) -> list[TieredScheduleSnapshotView]:
    views: list[TieredScheduleSnapshotView] = []
    for item in items:
        views.append(to_tiered_schedule_snapshot_view(item))
    return views


def sum_tiered_schedule_snapshot_view(view: TieredScheduleSnapshotView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_threshold = float(view.threshold)
    parsed_retries = int(view.retries)
    return float(parsed_quantity) + parsed_threshold + float(parsed_retries)


@dataclass
class TieredScheduleSnapshotService:
    """Moves tiered schedule snapshots through their life cycle and keeps a journal of what it did."""

    store: TieredScheduleSnapshotStore
    validator: TieredScheduleSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: TieredScheduleSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredScheduleSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredScheduleSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schedule snapshot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_schedule_snapshot_service(
    store: TieredScheduleSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> TieredScheduleSnapshotService:
    return TieredScheduleSnapshotService(
        store=store,
        validator=default_tiered_schedule_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_schedule_snapshot_engine(flags),
    )


def tiered_schedule_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_tiered_schedule_snapshot_code(code: str) -> str:
    """Puts a tiered schedule snapshot code in its canonical TSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSS-"):
        return clean
    return f"TSS-{clean.replace(' ', '-')}"


def probe_tiered_schedule_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-schedule-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_export_snapshots_for_snapshot(items: list[BatchedExportSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tiered_schedule_snapshots_from_snapshot(
    items: list[BatchedExportSnapshot],
) -> list[TieredScheduleSnapshot]:
    out: list[TieredScheduleSnapshot] = []
    for item in items:
        derived = new_tiered_schedule_snapshot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_tiered_schedule_snapshot(item: TieredScheduleSnapshot) -> str:
    return normalize_regional_export_group_code(item.code)
