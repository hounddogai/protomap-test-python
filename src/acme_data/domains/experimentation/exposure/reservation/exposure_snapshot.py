"""Exposure snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureSnapshotStatus(StrEnum):
    """Where a exposure snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExposureSnapshot:
    """One exposure snapshot, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    currency: str
    country: str
    bytes_scanned: int
    starts_at: int
    limit: int
    status: ExposureSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExposureSnapshotStatus) -> bool:
        match self.status:
            case ExposureSnapshotStatus.IDLE:
                return next_ == ExposureSnapshotStatus.WARMING or next_ == ExposureSnapshotStatus.READY
            case ExposureSnapshotStatus.WARMING:
                return next_ == ExposureSnapshotStatus.DRAINING or next_ == ExposureSnapshotStatus.STOPPED
            case ExposureSnapshotStatus.READY:
                return next_ == ExposureSnapshotStatus.DRAINING or next_ == ExposureSnapshotStatus.STOPPED
            case ExposureSnapshotStatus.DRAINING:
                match next_:
                    case ExposureSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) - float(self.starts_at), 2)

    def copy(self) -> ExposureSnapshot:
        return ExposureSnapshot(
            code=self.code,
            title=self.title,
            region=self.region,
            currency=self.currency,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            starts_at=self.starts_at,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_exposure_snapshot(code: str, title: str) -> ExposureSnapshot:
    """Starts a exposure snapshot in status idle."""
    return ExposureSnapshot(
        code=code,
        title=title,
        region="",
        currency="",
        country="",
        bytes_scanned=0,
        starts_at=0,
        limit=0,
        status=ExposureSnapshotStatus.IDLE,
    )


class ExposureSnapshotRule(Protocol):
    """A rule a exposure snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ExposureSnapshot) -> list[str]: ...


@dataclass
class ExposureSnapshotLimitRangeRule:
    min: int
    max: int

    def check(self, item: ExposureSnapshot) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ExposureSnapshotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExposureSnapshot) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: ExposureSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureSnapshotRequiredRegionRule:
    message: str

    def check(self, item: ExposureSnapshot) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureSnapshotRequiredCurrencyRule:
    message: str

    def check(self, item: ExposureSnapshot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureSnapshotValidator:
    """Runs every rule of a exposure snapshot."""

    rules: list[ExposureSnapshotRule]

    def validate(self, item: ExposureSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_snapshot_validator() -> ExposureSnapshotValidator:
    return ExposureSnapshotValidator(
        rules=[ExposureSnapshotLimitRangeRule(min=120, max=86400), ExposureSnapshotBytesScannedRangeRule(min=1000, max=3600), ExposureSnapshotCodeLengthRule(max_length=255), ExposureSnapshotRequiredRegionRule(message="exposure snapshot needs this field"), ExposureSnapshotRequiredCurrencyRule(message="exposure snapshot needs a value")],
    )


class ExposureSnapshotStore(Protocol):
    """Keeps exposure snapshots by code."""

    def find(self, code: str) -> ExposureSnapshot | None: ...

    def save(self, item: ExposureSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureSnapshot]: ...


@dataclass
class MemoryExposureSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureSnapshot]
    order: list[str]

    def find(self, code: str) -> ExposureSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureSnapshot) -> None:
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

    def list(self) -> list[ExposureSnapshot]:
        out: list[ExposureSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_snapshot_store() -> ExposureSnapshotStore:
    return MemoryExposureSnapshotStore(items={}, order=[])


@dataclass
class CachedExposureSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureSnapshotStore
    entries: dict[str, ExposureSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureSnapshot]:
        return self.inner.list()


def new_cached_exposure_snapshot_store(
    inner: MemoryExposureSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ExposureSnapshotStore:
    return CachedExposureSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureSnapshotQuery:
    """Selects exposure snapshots. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureSnapshot]) -> list[ExposureSnapshot]:
        matched: list[ExposureSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_snapshots(store: ExposureSnapshotStore, query: ExposureSnapshotQuery) -> list[ExposureSnapshot]:
    return query.apply(store.list())


class ExposureSnapshotAdjuster(Protocol):
    """One step of the exposure snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureSnapshot, value: float) -> float: ...


@dataclass
class CapExposureSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredExposureSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumExposureSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExposureSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionExposureSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ExposureSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureSnapshotEngine:
    """Runs the exposure snapshot steps in order and keeps a trace of each."""

    steps: list[ExposureSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureSnapshot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_snapshot_engine() -> ExposureSnapshotEngine:
    return ExposureSnapshotEngine(
        steps=[CapExposureSnapshotAdjuster(cap=19775.0), TieredExposureSnapshotAdjuster(bounds=[143.0, 2688.0, 3698.0], rates=[0.84, 0.82, 0.94]), MinimumExposureSnapshotAdjuster(minimum=49.8), PercentExposureSnapshotAdjuster(percent=-13.9), RegionExposureSnapshotAdjuster(factors={"central": 1.23, "retail": 0.74, "south": 1.38})],
        trace=[],
        floor=4.6,
        ceiling=95207.2,
    )


@dataclass
class ExposureSnapshotView:
    """How screens and exports show a exposure snapshot."""

    code: str
    title: str
    region: str
    currency: str
    country_text: str
    bytes_scanned: str
    starts_at_text: str
    limit: str
    status_label: str


def to_exposure_snapshot_view(item: ExposureSnapshot) -> ExposureSnapshotView:
    return ExposureSnapshotView(
        code=item.code,
        title=item.title,
        region=item.region,
        currency=truncate(item.currency, 120),
        country_text=truncate(item.country, 80),
        bytes_scanned=str(item.bytes_scanned),
        starts_at_text=str(item.starts_at),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_snapshot_views(items: list[ExposureSnapshot]) -> list[ExposureSnapshotView]:
    views: list[ExposureSnapshotView] = []
    for item in items:
        views.append(to_exposure_snapshot_view(item))
    return views


def sum_exposure_snapshot_view(view: ExposureSnapshotView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_starts_at = int(view.starts_at_text)
    parsed_limit = int(view.limit)
    return float(parsed_bytes_scanned) + float(parsed_starts_at) + float(parsed_limit)


@dataclass
class ExposureSnapshotReport:
    """Totals of exposure snapshots by region."""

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


def build_exposure_snapshot_report(
    title: str,
    items: list[ExposureSnapshot],
    clock: Clock,
) -> ExposureSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ExposureSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureSnapshotManager:
    """Moves exposure snapshots through their life cycle and keeps a journal of what it did."""

    store: ExposureSnapshotStore
    validator: ExposureSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: ExposureSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure snapshot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_snapshot_manager(store: ExposureSnapshotStore, clock: Clock) -> ExposureSnapshotManager:
    return ExposureSnapshotManager(
        store=store,
        validator=default_exposure_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_snapshot_engine(),
    )


def exposure_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def exposure_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5045.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5045.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_exposure_snapshot_code(code: str) -> str:
    """Puts a exposure snapshot code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"


def exposure_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
