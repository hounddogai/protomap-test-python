"""Pending snapshot schedules: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.digest.capped_cell_run_estimate import classify_capped_cell_run_estimate
from acme_data.domains.notebooks.cell_run.digest.legacy_cell_run_draft import LegacyCellRunDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingSnapshotScheduleStatus(StrEnum):
    """Where a pending snapshot schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingSnapshotSchedule:
    """One pending snapshot schedule, with what the planners need to act on it."""

    code: str
    label: str
    source: str
    unit: str
    external_ref: str
    owner_team: str
    title: str
    capacity: int
    status: PendingSnapshotScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotScheduleStatus) -> bool:
        match self.status:
            case PendingSnapshotScheduleStatus.PLANNED:
                match next_:
                    case PendingSnapshotScheduleStatus.COMPLETED:
                        return True
                return False
            case PendingSnapshotScheduleStatus.SCHEDULED:
                match next_:
                    case PendingSnapshotScheduleStatus.CANCELLED:
                        return True
                return False
            case PendingSnapshotScheduleStatus.IN_PROGRESS:
                match next_:
                    case PendingSnapshotScheduleStatus.COMPLETED | PendingSnapshotScheduleStatus.CANCELLED:
                        return True
                return False
            case PendingSnapshotScheduleStatus.COMPLETED:
                match next_:
                    case PendingSnapshotScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingSnapshotScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending snapshot schedule'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> PendingSnapshotSchedule:
        return PendingSnapshotSchedule(
            code=self.code,
            label=self.label,
            source=self.source,
            unit=self.unit,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            title=self.title,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_snapshot_schedule(code: str, label: str) -> PendingSnapshotSchedule:
    """Starts a pending snapshot schedule in status planned."""
    return PendingSnapshotSchedule(
        code=code,
        label=label,
        source="",
        unit="",
        external_ref="",
        owner_team="",
        title="",
        capacity=0,
        status=PendingSnapshotScheduleStatus.PLANNED,
    )


class PendingSnapshotScheduleRule(Protocol):
    """A rule a pending snapshot schedule must pass. Check returns its problems, or none."""

    def check(self, item: PendingSnapshotSchedule) -> list[str]: ...


@dataclass
class PendingSnapshotScheduleRequiredSourceRule:
    message: str

    def check(self, item: PendingSnapshotSchedule) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSnapshotScheduleCodeLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingSnapshotSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class PendingSnapshotScheduleSourceLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotSchedule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotScheduleRequiredCodeRule:
    message: str

    def check(self, item: PendingSnapshotSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSnapshotScheduleValidator:
    """Runs every rule of a pending snapshot schedule."""

    rules: list[PendingSnapshotScheduleRule]

    def validate(self, item: PendingSnapshotSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingSnapshotSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSnapshotSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_snapshot_schedule_validator() -> PendingSnapshotScheduleValidator:
    return PendingSnapshotScheduleValidator(
        rules=[PendingSnapshotScheduleRequiredSourceRule(message="pending snapshot schedule needs this field"), PendingSnapshotScheduleCodeLengthRule(max_length=86400), PendingSnapshotScheduleAllowedLabelRule(allowed=["global", "primary"]), PendingSnapshotScheduleSourceLengthRule(max_length=1000), PendingSnapshotScheduleRequiredCodeRule(message="pending snapshot schedule needs an entry")],
    )


class PendingSnapshotScheduleStore(Protocol):
    """Keeps pending snapshot schedules by code."""

    def find(self, code: str) -> PendingSnapshotSchedule | None: ...

    def save(self, item: PendingSnapshotSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSnapshotSchedule]: ...


@dataclass
class MemoryPendingSnapshotScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSnapshotSchedule]
    order: list[str]

    def find(self, code: str) -> PendingSnapshotSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSnapshotSchedule) -> None:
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

    def list(self) -> list[PendingSnapshotSchedule]:
        out: list[PendingSnapshotSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_snapshot_schedule_store() -> PendingSnapshotScheduleStore:
    return MemoryPendingSnapshotScheduleStore(items={}, order=[])


@dataclass
class CachedPendingSnapshotScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSnapshotScheduleStore
    entries: dict[str, PendingSnapshotSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSnapshotSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSnapshotSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSnapshotSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSnapshotSchedule]:
        return self.inner.list()


def new_cached_pending_snapshot_schedule_store(
    inner: MemoryPendingSnapshotScheduleStore,
    ttl: int,
    clock: Clock,
) -> PendingSnapshotScheduleStore:
    return CachedPendingSnapshotScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSnapshotScheduleQuery:
    """Selects pending snapshot schedules. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSnapshotSchedule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSnapshotSchedule]) -> list[PendingSnapshotSchedule]:
        matched: list[PendingSnapshotSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_snapshot_schedules(
    store: PendingSnapshotScheduleStore,
    query: PendingSnapshotScheduleQuery,
) -> list[PendingSnapshotSchedule]:
    return query.apply(store.list())


class PendingSnapshotScheduleAdjuster(Protocol):
    """One step of the pending snapshot schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float: ...


@dataclass
class PercentPendingSnapshotScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingSnapshotScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingSnapshotScheduleCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingPendingSnapshotScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingSnapshotScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingSnapshotScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingSnapshotSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingSnapshotScheduleEngine:
    """Runs the pending snapshot schedule steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingSnapshotSchedule) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingSnapshotSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_snapshot_schedule_engine() -> PendingSnapshotScheduleEngine:
    return PendingSnapshotScheduleEngine(
        steps=[PercentPendingSnapshotScheduleAdjuster(percent=-21.8), MinimumPendingSnapshotScheduleAdjuster(minimum=47.3), PendingSnapshotScheduleCapacityOffsetAdjuster(weight=1.02), RoundingPendingSnapshotScheduleAdjuster(step=0.05), CapPendingSnapshotScheduleAdjuster(cap=794.0), TieredPendingSnapshotScheduleAdjuster(bounds=[5224.0, 5308.0, 8783.0], rates=[0.95, 0.8, 1.2])],
        trace=[],
        floor=1.0,
        ceiling=58767.9,
    )


@dataclass
class PendingSnapshotScheduleReport:
    """Totals of pending snapshot schedules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_pending_snapshot_schedule_report(
    title: str,
    items: list[PendingSnapshotSchedule],
    clock: Clock,
) -> PendingSnapshotScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingSnapshotScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingSnapshotScheduleManager:
    """Moves pending snapshot schedules through their life cycle and keeps a journal of what it did."""

    store: PendingSnapshotScheduleStore
    validator: PendingSnapshotScheduleValidator
    clock: Clock
    journal: list[str]
    engine: PendingSnapshotScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending snapshot schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingSnapshotScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending snapshot schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingSnapshotScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending snapshot schedule {code} not found")
        result = self.engine.price(item)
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


def new_pending_snapshot_schedule_manager(
    store: PendingSnapshotScheduleStore,
    clock: Clock,
) -> PendingSnapshotScheduleManager:
    return PendingSnapshotScheduleManager(
        store=store,
        validator=default_pending_snapshot_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_snapshot_schedule_engine(),
    )


def pending_snapshot_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_snapshot_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_snapshot_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_legacy_cell_run_drafts_for_schedule(items: list[LegacyCellRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_pending_snapshot_schedules_from_draft(items: list[LegacyCellRunDraft]) -> list[PendingSnapshotSchedule]:
    out: list[PendingSnapshotSchedule] = []
    for item in items:
        derived = new_pending_snapshot_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_pending_snapshot_schedule(item: PendingSnapshotSchedule) -> str:
    return classify_capped_cell_run_estimate(item.measured_value())
