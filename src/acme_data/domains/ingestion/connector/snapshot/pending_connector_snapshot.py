"""Pending connector snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingConnectorSnapshotStatus(StrEnum):
    """Where a pending connector snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingConnectorSnapshot:
    """A pending connector snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    pinned: bool
    capacity: int
    sequence: int
    active: bool
    phone: str
    drift: float
    channel: str
    status: PendingConnectorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConnectorSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingConnectorSnapshotStatus) -> bool:
        match self.status:
            case PendingConnectorSnapshotStatus.PROPOSED:
                match next_:
                    case PendingConnectorSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case PendingConnectorSnapshotStatus.APPROVED:
                match next_:
                    case PendingConnectorSnapshotStatus.REJECTED | PendingConnectorSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case PendingConnectorSnapshotStatus.REJECTED:
                match next_:
                    case PendingConnectorSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConnectorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending connector snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - self.drift, 2)

    def copy(self) -> PendingConnectorSnapshot:
        return PendingConnectorSnapshot(
            code=self.code,
            label=self.label,
            summary=self.summary,
            pinned=self.pinned,
            capacity=self.capacity,
            sequence=self.sequence,
            active=self.active,
            phone=self.phone,
            drift=self.drift,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_connector_snapshot(code: str, label: str) -> PendingConnectorSnapshot:
    """Starts a pending connector snapshot in status proposed."""
    return PendingConnectorSnapshot(
        code=code,
        label=label,
        summary="",
        pinned=False,
        capacity=0,
        sequence=0,
        active=False,
        phone="",
        drift=0.0,
        channel="",
        status=PendingConnectorSnapshotStatus.PROPOSED,
    )


class PendingConnectorSnapshotRule(Protocol):
    """A rule a pending connector snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PendingConnectorSnapshot) -> list[str]: ...


@dataclass
class PendingConnectorSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: PendingConnectorSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConnectorSnapshotRequiredLabelRule:
    message: str

    def check(self, item: PendingConnectorSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConnectorSnapshotCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PendingConnectorSnapshot) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class PendingConnectorSnapshotRequiredCodeRule:
    message: str

    def check(self, item: PendingConnectorSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConnectorSnapshotPinnedGuardRule:
    limit: int

    def check(self, item: PendingConnectorSnapshot) -> list[str]:
        if item.pinned and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingConnectorSnapshotValidator:
    """Runs every rule of a pending connector snapshot."""

    rules: list[PendingConnectorSnapshotRule]

    def validate(self, item: PendingConnectorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingConnectorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConnectorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_connector_snapshot_validator() -> PendingConnectorSnapshotValidator:
    return PendingConnectorSnapshotValidator(
        rules=[PendingConnectorSnapshotCodeLengthRule(max_length=16), PendingConnectorSnapshotRequiredLabelRule(message="pending connector snapshot needs a value"), PendingConnectorSnapshotCapacityRangeRule(min=32, max=64), PendingConnectorSnapshotRequiredCodeRule(message="pending connector snapshot needs an entry"), PendingConnectorSnapshotPinnedGuardRule(limit=80)],
    )


class PendingConnectorSnapshotStore(Protocol):
    """Keeps pending connector snapshots by code."""

    def find(self, code: str) -> PendingConnectorSnapshot | None: ...

    def save(self, item: PendingConnectorSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConnectorSnapshot]: ...


@dataclass
class MemoryPendingConnectorSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConnectorSnapshot]
    order: list[str]

    def find(self, code: str) -> PendingConnectorSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConnectorSnapshot) -> None:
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

    def list(self) -> list[PendingConnectorSnapshot]:
        out: list[PendingConnectorSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_connector_snapshot_store() -> PendingConnectorSnapshotStore:
    return MemoryPendingConnectorSnapshotStore(items={}, order=[])


@dataclass
class CachedPendingConnectorSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConnectorSnapshotStore
    entries: dict[str, PendingConnectorSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConnectorSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConnectorSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConnectorSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConnectorSnapshot]:
        return self.inner.list()


def new_cached_pending_connector_snapshot_store(
    inner: MemoryPendingConnectorSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PendingConnectorSnapshotStore:
    return CachedPendingConnectorSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConnectorSnapshotQuery:
    """Selects pending connector snapshots. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConnectorSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConnectorSnapshot]) -> list[PendingConnectorSnapshot]:
        matched: list[PendingConnectorSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_connector_snapshots(
    store: PendingConnectorSnapshotStore,
    query: PendingConnectorSnapshotQuery,
) -> list[PendingConnectorSnapshot]:
    return query.apply(store.list())


class PendingConnectorSnapshotAdjuster(Protocol):
    """One step of the pending connector snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float: ...


@dataclass
class PendingConnectorSnapshotDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class FlaggedPendingConnectorSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingConnectorSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelPendingConnectorSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingConnectorSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingConnectorSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConnectorSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingConnectorSnapshotEngine:
    """Runs the pending connector snapshot steps in order and keeps a trace of each."""

    steps: list[PendingConnectorSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingConnectorSnapshot) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingConnectorSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_connector_snapshot_engine(flags: Registry) -> PendingConnectorSnapshotEngine:
    return PendingConnectorSnapshotEngine(
        steps=[PendingConnectorSnapshotDriftOffsetAdjuster(weight=0.67), FlaggedPendingConnectorSnapshotAdjuster(flags=flags, flag="pending-connector-snapshot-manual", percent=8.0), RoundingPendingConnectorSnapshotAdjuster(step=0.05), ChannelPendingConnectorSnapshotAdjuster(factors={"west": 0.91, "central": 1.0}), CapPendingConnectorSnapshotAdjuster(cap=1890.0), TieredPendingConnectorSnapshotAdjuster(bounds=[1424.0, 7366.0, 9172.0], rates=[1.18, 0.88, 1.12])],
        trace=[],
        floor=2.9,
        ceiling=60552.6,
    )


@dataclass
class PendingConnectorSnapshotView:
    """How screens and exports show a pending connector snapshot."""

    code: str
    label: str
    summary_text: str
    pinned: str
    capacity: str
    sequence: str
    active_text: str
    phone: str
    drift_text: str
    channel: str
    status_label: str


def to_pending_connector_snapshot_view(item: PendingConnectorSnapshot) -> PendingConnectorSnapshotView:
    return PendingConnectorSnapshotView(
        code=truncate(item.code, 80),
        label=item.label,
        summary_text=item.summary,
        pinned=f"{item.pinned}",
        capacity=str(item.capacity),
        sequence=str(item.sequence),
        active_text=f"{item.active}",
        phone=item.phone,
        drift_text=format(item.drift, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_pending_connector_snapshot_views(
    items: list[PendingConnectorSnapshot],
) -> list[PendingConnectorSnapshotView]:
    views: list[PendingConnectorSnapshotView] = []
    for item in items:
        views.append(to_pending_connector_snapshot_view(item))
    return views


def sum_pending_connector_snapshot_view(view: PendingConnectorSnapshotView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_sequence = int(view.sequence)
    parsed_drift = float(view.drift_text)
    return float(parsed_capacity) + float(parsed_sequence) + parsed_drift


@dataclass
class PendingConnectorSnapshotReport:
    """Totals of pending connector snapshots by channel."""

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


def build_pending_connector_snapshot_report(
    title: str,
    items: list[PendingConnectorSnapshot],
    clock: Clock,
) -> PendingConnectorSnapshotReport:
    groups: dict[str, list[PendingConnectorSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingConnectorSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PendingConnectorSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingConnectorSnapshotDesk:
    """Moves pending connector snapshots through their life cycle and keeps a journal of what it did."""

    store: PendingConnectorSnapshotStore
    validator: PendingConnectorSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: PendingConnectorSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending connector snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingConnectorSnapshotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending connector snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingConnectorSnapshotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending connector snapshot {code} not found")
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


def new_pending_connector_snapshot_desk(
    store: PendingConnectorSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> PendingConnectorSnapshotDesk:
    return PendingConnectorSnapshotDesk(
        store=store,
        validator=default_pending_connector_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_connector_snapshot_engine(flags),
    )


def pending_connector_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_connector_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16079.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16079.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_pending_connector_snapshot(score: float) -> str:
    """Names the band a pending connector snapshot score falls in."""
    if score < 21.0:
        return "low"
    if score < 24.5:
        return "elevated"
    if score < 37.7:
        return "watch"
    if score < 40.8:
        return "ok"
    return "medium"


def normalize_pending_connector_snapshot_code(code: str) -> str:
    """Puts a pending connector snapshot code in its canonical PCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCS-"):
        return clean
    return f"PCS-{clean.replace(' ', '-')}"
