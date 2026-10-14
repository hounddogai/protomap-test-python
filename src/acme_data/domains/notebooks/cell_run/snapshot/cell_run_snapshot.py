"""Cell run snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunSnapshotStatus(StrEnum):
    """Where a cell run snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunSnapshot:
    """The record of a cell run snapshot and its current status."""

    code: str
    label: str
    expires_at: int
    contact_email: str
    source: str
    status: CellRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunSnapshotStatus) -> bool:
        match self.status:
            case CellRunSnapshotStatus.CREATED:
                return next_ == CellRunSnapshotStatus.VALIDATED or next_ == CellRunSnapshotStatus.PUBLISHED
            case CellRunSnapshotStatus.VALIDATED:
                match next_:
                    case CellRunSnapshotStatus.RETIRED:
                        return True
                return False
            case CellRunSnapshotStatus.PUBLISHED:
                return next_ == CellRunSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: CellRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'cell run snapshot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> CellRunSnapshot:
        return CellRunSnapshot(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            contact_email=self.contact_email,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cell_run_snapshot(code: str, label: str) -> CellRunSnapshot:
    """Starts a cell run snapshot in status created."""
    return CellRunSnapshot(
        code=code,
        label=label,
        expires_at=0,
        contact_email="",
        source="",
        status=CellRunSnapshotStatus.CREATED,
    )


class CellRunSnapshotRule(Protocol):
    """A rule a cell run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CellRunSnapshot) -> list[str]: ...


@dataclass
class CellRunSnapshotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunSnapshot) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunSnapshotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CellRunSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class CellRunSnapshotRequiredCodeRule:
    message: str

    def check(self, item: CellRunSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunSnapshotValidator:
    """Runs every rule of a cell run snapshot."""

    rules: list[CellRunSnapshotRule]

    def validate(self, item: CellRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_snapshot_validator() -> CellRunSnapshotValidator:
    return CellRunSnapshotValidator(
        rules=[CellRunSnapshotExpiresAtRangeRule(min=16, max=120), CellRunSnapshotAllowedLabelRule(allowed=["weighted"]), CellRunSnapshotRequiredCodeRule(message="cell run snapshot needs this field")],
    )


class CellRunSnapshotStore(Protocol):
    """Keeps cell run snapshots by code."""

    def find(self, code: str) -> CellRunSnapshot | None: ...

    def save(self, item: CellRunSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunSnapshot]: ...


@dataclass
class MemoryCellRunSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunSnapshot]
    order: list[str]

    def find(self, code: str) -> CellRunSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunSnapshot) -> None:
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

    def list(self) -> list[CellRunSnapshot]:
        out: list[CellRunSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_snapshot_store() -> CellRunSnapshotStore:
    return MemoryCellRunSnapshotStore(items={}, order=[])


@dataclass
class CachedCellRunSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunSnapshotStore
    entries: dict[str, CellRunSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunSnapshot]:
        return self.inner.list()


def new_cached_cell_run_snapshot_store(
    inner: MemoryCellRunSnapshotStore,
    ttl: int,
    clock: Clock,
) -> CellRunSnapshotStore:
    return CachedCellRunSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunSnapshotQuery:
    """Selects cell run snapshots. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunSnapshot]) -> list[CellRunSnapshot]:
        matched: list[CellRunSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_snapshots(store: CellRunSnapshotStore, query: CellRunSnapshotQuery) -> list[CellRunSnapshot]:
    return query.apply(store.list())


class CellRunSnapshotModifier(Protocol):
    """One step of the cell run snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunSnapshot, value: float) -> float: ...


@dataclass
class PercentCellRunSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceCellRunSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CellRunSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCellRunSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunSnapshotEngine:
    """Runs the cell run snapshot steps in order and keeps a trace of each."""

    steps: list[CellRunSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CellRunSnapshot) -> float:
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

    def evaluate_all(self, items: list[CellRunSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cell_run_snapshot_engine() -> CellRunSnapshotEngine:
    return CellRunSnapshotEngine(
        steps=[PercentCellRunSnapshotAdjuster(percent=-6.1), TieredCellRunSnapshotAdjuster(bounds=[479.0, 525.0], rates=[0.91, 1.02]), SourceCellRunSnapshotAdjuster(factors={"north": 1.29}), MinimumCellRunSnapshotAdjuster(minimum=49.9)],
        trace=[],
        floor=1.4,
        ceiling=62152.8,
    )


@dataclass
class CellRunSnapshotView:
    """How screens and exports show a cell run snapshot."""

    code: str
    label: str
    expires_at_text: str
    contact_email: str
    source: str
    status_label: str


def to_cell_run_snapshot_view(item: CellRunSnapshot) -> CellRunSnapshotView:
    return CellRunSnapshotView(
        code=item.code,
        label=truncate(item.label, 80),
        expires_at_text=str(item.expires_at),
        contact_email=truncate(item.contact_email, 40),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_snapshot_views(items: list[CellRunSnapshot]) -> list[CellRunSnapshotView]:
    views: list[CellRunSnapshotView] = []
    for item in items:
        views.append(to_cell_run_snapshot_view(item))
    return views


def sum_cell_run_snapshot_view(view: CellRunSnapshotView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class CellRunSnapshotReport:
    """Totals of cell run snapshots by source."""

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


def build_cell_run_snapshot_report(title: str, items: list[CellRunSnapshot], clock: Clock) -> CellRunSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CellRunSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunSnapshotService:
    """Moves cell run snapshots through their life cycle and keeps a journal of what it did."""

    store: CellRunSnapshotStore
    validator: CellRunSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: CellRunSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run snapshot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_snapshot_service(store: CellRunSnapshotStore, clock: Clock) -> CellRunSnapshotService:
    return CellRunSnapshotService(
        store=store,
        validator=default_cell_run_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_snapshot_engine(),
    )


def probe_cell_run_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def cell_run_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
