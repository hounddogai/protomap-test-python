"""Cell run bundles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CellRunBundleStatus(StrEnum):
    """Where a cell run bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CellRunBundle:
    """A cell run bundle. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    weight: float
    duration_minutes: int
    channel: str
    quantity: int
    created_at: int
    visible: bool
    status: CellRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunBundleStatus) -> bool:
        match self.status:
            case CellRunBundleStatus.REQUESTED:
                match next_:
                    case CellRunBundleStatus.REVOKED | CellRunBundleStatus.EXPIRED:
                        return True
                return False
            case CellRunBundleStatus.GRANTED:
                match next_:
                    case CellRunBundleStatus.REVOKED:
                        return True
                return False
            case CellRunBundleStatus.REVOKED:
                match next_:
                    case CellRunBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'cell run bundle'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) * self.weight, 2)

    def copy(self) -> CellRunBundle:
        return CellRunBundle(
            code=self.code,
            label=self.label,
            region=self.region,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            quantity=self.quantity,
            created_at=self.created_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_cell_run_bundle(code: str, label: str) -> CellRunBundle:
    """Starts a cell run bundle in status requested."""
    return CellRunBundle(
        code=code,
        label=label,
        region="",
        weight=0.0,
        duration_minutes=0,
        channel="",
        quantity=0,
        created_at=0,
        visible=False,
        status=CellRunBundleStatus.REQUESTED,
    )


class CellRunBundleRule(Protocol):
    """A rule a cell run bundle must pass. Check returns its problems, or none."""

    def check(self, item: CellRunBundle) -> list[str]: ...


@dataclass
class CellRunBundleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CellRunBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class CellRunBundleRequiredLabelRule:
    message: str

    def check(self, item: CellRunBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunBundleRequiredChannelRule:
    message: str

    def check(self, item: CellRunBundle) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunBundleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBundle) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class CellRunBundleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBundle) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunBundleValidator:
    """Runs every rule of a cell run bundle."""

    rules: list[CellRunBundleRule]

    def validate(self, item: CellRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_bundle_validator() -> CellRunBundleValidator:
    return CellRunBundleValidator(
        rules=[CellRunBundleAllowedLabelRule(allowed=["tiered", "primary", "legacy"]), CellRunBundleRequiredLabelRule(message="cell run bundle needs a value"), CellRunBundleRequiredChannelRule(message="cell run bundle needs an entry"), CellRunBundleDurationMinutesRangeRule(min=16, max=64), CellRunBundleCreatedAtRangeRule(min=64, max=3600)],
    )


class CellRunBundleStore(Protocol):
    """Keeps cell run bundles by code."""

    def find(self, code: str) -> CellRunBundle | None: ...

    def save(self, item: CellRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunBundle]: ...


@dataclass
class MemoryCellRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunBundle]
    order: list[str]

    def find(self, code: str) -> CellRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunBundle) -> None:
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

    def list(self) -> list[CellRunBundle]:
        out: list[CellRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_bundle_store() -> CellRunBundleStore:
    return MemoryCellRunBundleStore(items={}, order=[])


@dataclass
class CachedCellRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunBundleStore
    entries: dict[str, CellRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunBundle]:
        return self.inner.list()


def new_cached_cell_run_bundle_store(inner: MemoryCellRunBundleStore, ttl: int, clock: Clock) -> CellRunBundleStore:
    return CachedCellRunBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunBundleQuery:
    """Selects cell run bundles. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunBundle]) -> list[CellRunBundle]:
        matched: list[CellRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_bundles(store: CellRunBundleStore, query: CellRunBundleQuery) -> list[CellRunBundle]:
    return query.apply(store.list())


class CellRunBundleModifier(Protocol):
    """One step of the cell run bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunBundle, value: float) -> float: ...


@dataclass
class RoundingCellRunBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCellRunBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCellRunBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCellRunBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCellRunBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunBundleEngine:
    """Runs the cell run bundle steps in order and keeps a trace of each."""

    steps: list[CellRunBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunBundle) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_bundle_engine(flags: Registry) -> CellRunBundleEngine:
    return CellRunBundleEngine(
        steps=[RoundingCellRunBundleAdjuster(step=0.25), CapCellRunBundleAdjuster(cap=43758.0), FlaggedCellRunBundleAdjuster(flags=flags, flag="cell-run-bundle-adaptive", percent=9.5), TieredCellRunBundleAdjuster(bounds=[923.0, 3525.0, 3993.0, 9905.0], rates=[0.85, 0.91, 1.1, 0.95]), MinimumCellRunBundleAdjuster(minimum=4.7)],
        trace=[],
        floor=0.5,
        ceiling=31722.0,
    )


@dataclass
class CellRunBundleCoordinator:
    """Moves cell run bundles through their life cycle and keeps a journal of what it did."""

    store: CellRunBundleStore
    validator: CellRunBundleValidator
    clock: Clock
    journal: list[str]
    engine: CellRunBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run bundle {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_bundle_coordinator(
    store: CellRunBundleStore,
    clock: Clock,
    flags: Registry,
) -> CellRunBundleCoordinator:
    return CellRunBundleCoordinator(
        store=store,
        validator=default_cell_run_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_bundle_engine(flags),
    )


def merge_cell_run_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cell_run_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def cell_run_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17269.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17269.0:
            break
        spent += amount
        accepted += 1
    return accepted
