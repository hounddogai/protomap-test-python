"""Dimension slots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.manifests.view_manifest import ViewManifest, classify_view_manifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionSlotStatus(StrEnum):
    """Where a dimension slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DimensionSlot:
    """One dimension slot, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    quantity: int
    grace_days: int
    timezone: str
    created_at: int
    tags: list[str]
    status: DimensionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DimensionSlotStatus) -> bool:
        match self.status:
            case DimensionSlotStatus.NEW:
                return next_ == DimensionSlotStatus.FAILED
            case DimensionSlotStatus.QUEUED:
                match next_:
                    case DimensionSlotStatus.RUNNING | DimensionSlotStatus.FAILED:
                        return True
                return False
            case DimensionSlotStatus.RUNNING:
                return next_ == DimensionSlotStatus.DONE
            case DimensionSlotStatus.DONE:
                return next_ == DimensionSlotStatus.FAILED
        return False

    def move_to(self, next_: DimensionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.cost * float(self.grace_days), 2)

    def copy(self) -> DimensionSlot:
        return DimensionSlot(
            code=self.code,
            name=self.name,
            cost=self.cost,
            quantity=self.quantity,
            grace_days=self.grace_days,
            timezone=self.timezone,
            created_at=self.created_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_slot(code: str, name: str) -> DimensionSlot:
    """Starts a dimension slot in status new."""
    return DimensionSlot(
        code=code,
        name=name,
        cost=0.0,
        quantity=0,
        grace_days=0,
        timezone="",
        created_at=0,
        tags=[],
        status=DimensionSlotStatus.NEW,
    )


class DimensionSlotRule(Protocol):
    """A rule a dimension slot must pass. Check returns its problems, or none."""

    def check(self, item: DimensionSlot) -> list[str]: ...


@dataclass
class DimensionSlotNameLengthRule:
    max_length: int

    def check(self, item: DimensionSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionSlotTimezoneLengthRule:
    max_length: int

    def check(self, item: DimensionSlot) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionSlotCodeLengthRule:
    max_length: int

    def check(self, item: DimensionSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DimensionSlot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionSlotCodePrefixRule:
    prefix: str

    def check(self, item: DimensionSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionSlotValidator:
    """Runs every rule of a dimension slot."""

    rules: list[DimensionSlotRule]

    def validate(self, item: DimensionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_slot_validator() -> DimensionSlotValidator:
    return DimensionSlotValidator(
        rules=[DimensionSlotNameLengthRule(max_length=64), DimensionSlotTimezoneLengthRule(max_length=1000), DimensionSlotCodeLengthRule(max_length=255), DimensionSlotQuantityRangeRule(min=64, max=1000), DimensionSlotCodePrefixRule(prefix="OPS")],
    )


class DimensionSlotStore(Protocol):
    """Keeps dimension slots by code."""

    def find(self, code: str) -> DimensionSlot | None: ...

    def save(self, item: DimensionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionSlot]: ...


@dataclass
class MemoryDimensionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionSlot]
    order: list[str]

    def find(self, code: str) -> DimensionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionSlot) -> None:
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

    def list(self) -> list[DimensionSlot]:
        out: list[DimensionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_slot_store() -> DimensionSlotStore:
    return MemoryDimensionSlotStore(items={}, order=[])


@dataclass
class CachedDimensionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionSlotStore
    entries: dict[str, DimensionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionSlot]:
        return self.inner.list()


def new_cached_dimension_slot_store(inner: MemoryDimensionSlotStore, ttl: int, clock: Clock) -> DimensionSlotStore:
    return CachedDimensionSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionSlotQuery:
    """Selects dimension slots. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionSlot]) -> list[DimensionSlot]:
        matched: list[DimensionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_slots(store: DimensionSlotStore, query: DimensionSlotQuery) -> list[DimensionSlot]:
    return query.apply(store.list())


class DimensionSlotAdjuster(Protocol):
    """One step of the dimension slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionSlot, value: float) -> float: ...


@dataclass
class MinimumDimensionSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDimensionSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDimensionSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDimensionSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DimensionSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDimensionSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionSlotEngine:
    """Runs the dimension slot steps in order and keeps a trace of each."""

    steps: list[DimensionSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionSlot) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_slot_engine(flags: Registry) -> DimensionSlotEngine:
    return DimensionSlotEngine(
        steps=[MinimumDimensionSlotAdjuster(minimum=25.1), CapDimensionSlotAdjuster(cap=33914.0), FlaggedDimensionSlotAdjuster(flags=flags, flag="dimension-slot-batched", percent=4.9), NameDimensionSlotAdjuster(factors={"north": 0.76, "retail": 1.03, "south": 1.07}), PercentDimensionSlotAdjuster(percent=-0.0)],
        trace=[],
        floor=3.9,
        ceiling=30744.1,
    )


@dataclass
class DimensionSlotView:
    """How screens and exports show a dimension slot."""

    code_text: str
    name: str
    cost: str
    quantity_text: str
    grace_days_text: str
    timezone_text: str
    created_at: str
    status_label: str


def to_dimension_slot_view(item: DimensionSlot) -> DimensionSlotView:
    return DimensionSlotView(
        code_text=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        quantity_text=str(item.quantity),
        grace_days_text=str(item.grace_days),
        timezone_text=item.timezone,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_slot_views(items: list[DimensionSlot]) -> list[DimensionSlotView]:
    views: list[DimensionSlotView] = []
    for item in items:
        views.append(to_dimension_slot_view(item))
    return views


def sum_dimension_slot_view(view: DimensionSlotView) -> float:
    parsed_cost = float(view.cost)
    parsed_quantity = int(view.quantity_text)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_cost + float(parsed_quantity) + float(parsed_grace_days)


@dataclass
class DimensionSlotReport:
    """Totals of dimension slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dimension_slot_report(title: str, items: list[DimensionSlot], clock: Clock) -> DimensionSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return DimensionSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionSlotManager:
    """Moves dimension slots through their life cycle and keeps a journal of what it did."""

    store: DimensionSlotStore
    validator: DimensionSlotValidator
    clock: Clock
    journal: list[str]
    engine: DimensionSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_dimension_slot_manager(store: DimensionSlotStore, clock: Clock, flags: Registry) -> DimensionSlotManager:
    return DimensionSlotManager(
        store=store,
        validator=default_dimension_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_slot_engine(flags),
    )


def dimension_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_dimension_slot_code(code: str) -> str:
    """Puts a dimension slot code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def classify_dimension_slot(score: float) -> str:
    """Names the band a dimension slot score falls in."""
    if score < 5.3:
        return "high"
    if score < 37.6:
        return "elevated"
    if score < 74.3:
        return "critical"
    return "watch"


def summarize_view_manifests_for_slot(items: list[ViewManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dimension_slots_from_manifest(items: list[ViewManifest]) -> list[DimensionSlot]:
    out: list[DimensionSlot] = []
    for item in items:
        derived = new_dimension_slot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_dimension_slot(item: DimensionSlot) -> str:
    return classify_view_manifest(item.adjusted_total())
