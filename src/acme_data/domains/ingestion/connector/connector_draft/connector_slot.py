"""Connector slots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorSlotStatus(StrEnum):
    """Where a connector slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConnectorSlot:
    """One connector slot, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    starts_at: int
    currency: str
    dataset_id: str
    status: ConnectorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConnectorSlotStatus) -> bool:
        match self.status:
            case ConnectorSlotStatus.PROPOSED:
                return next_ == ConnectorSlotStatus.REJECTED
            case ConnectorSlotStatus.APPROVED:
                match next_:
                    case ConnectorSlotStatus.REJECTED | ConnectorSlotStatus.WITHDRAWN:
                        return True
                return False
            case ConnectorSlotStatus.REJECTED:
                match next_:
                    case ConnectorSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'connector slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> ConnectorSlot:
        return ConnectorSlot(
            code=self.code,
            title=self.title,
            notes=self.notes,
            starts_at=self.starts_at,
            currency=self.currency,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_slot(code: str, title: str) -> ConnectorSlot:
    """Starts a connector slot in status proposed."""
    return ConnectorSlot(
        code=code,
        title=title,
        notes="",
        starts_at=0,
        currency="",
        dataset_id="",
        status=ConnectorSlotStatus.PROPOSED,
    )


class ConnectorSlotRule(Protocol):
    """A rule a connector slot must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorSlot) -> list[str]: ...


@dataclass
class ConnectorSlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ConnectorSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class ConnectorSlotNotesLengthRule:
    max_length: int

    def check(self, item: ConnectorSlot) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorSlotCurrencyLengthRule:
    max_length: int

    def check(self, item: ConnectorSlot) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorSlotValidator:
    """Runs every rule of a connector slot."""

    rules: list[ConnectorSlotRule]

    def validate(self, item: ConnectorSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_slot_validator() -> ConnectorSlotValidator:
    return ConnectorSlotValidator(
        rules=[ConnectorSlotAllowedTitleRule(allowed=["strict", "fallback", "fallback"]), ConnectorSlotNotesLengthRule(max_length=86400), ConnectorSlotCurrencyLengthRule(max_length=32)],
    )


class ConnectorSlotStore(Protocol):
    """Keeps connector slots by code."""

    def find(self, code: str) -> ConnectorSlot | None: ...

    def save(self, item: ConnectorSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorSlot]: ...


@dataclass
class MemoryConnectorSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorSlot]
    order: list[str]

    def find(self, code: str) -> ConnectorSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorSlot) -> None:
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

    def list(self) -> list[ConnectorSlot]:
        out: list[ConnectorSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_slot_store() -> ConnectorSlotStore:
    return MemoryConnectorSlotStore(items={}, order=[])


@dataclass
class CachedConnectorSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorSlotStore
    entries: dict[str, ConnectorSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorSlot]:
        return self.inner.list()


def new_cached_connector_slot_store(inner: MemoryConnectorSlotStore, ttl: int, clock: Clock) -> ConnectorSlotStore:
    return CachedConnectorSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorSlotQuery:
    """Selects connector slots. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorSlot]) -> list[ConnectorSlot]:
        matched: list[ConnectorSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_slots(store: ConnectorSlotStore, query: ConnectorSlotQuery) -> list[ConnectorSlot]:
    return query.apply(store.list())


class ConnectorSlotStep(Protocol):
    """One step of the connector slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorSlot, value: float) -> float: ...


@dataclass
class TitleConnectorSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConnectorSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedConnectorSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConnectorSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapConnectorSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConnectorSlotStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ConnectorSlot, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class ConnectorSlotEngine:
    """Runs the connector slot steps in order and keeps a trace of each."""

    steps: list[ConnectorSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorSlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_slot_engine(flags: Registry) -> ConnectorSlotEngine:
    return ConnectorSlotEngine(
        steps=[TitleConnectorSlotAdjuster(factors={"retail": 1.02}), FlaggedConnectorSlotAdjuster(flags=flags, flag="connector-slot-rolling", percent=-9.2), MinimumConnectorSlotAdjuster(minimum=17.7), CapConnectorSlotAdjuster(cap=43111.0), ConnectorSlotStartsAtOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=4.3,
        ceiling=62476.8,
    )


@dataclass
class ConnectorSlotView:
    """How screens and exports show a connector slot."""

    code: str
    title: str
    notes: str
    starts_at_text: str
    currency: str
    dataset_id_text: str
    status_label: str


def to_connector_slot_view(item: ConnectorSlot) -> ConnectorSlotView:
    return ConnectorSlotView(
        code=item.code,
        title=item.title,
        notes=item.notes,
        starts_at_text=str(item.starts_at),
        currency=item.currency,
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_connector_slot_views(items: list[ConnectorSlot]) -> list[ConnectorSlotView]:
    views: list[ConnectorSlotView] = []
    for item in items:
        views.append(to_connector_slot_view(item))
    return views


def sum_connector_slot_view(view: ConnectorSlotView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_starts_at)


def connector_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def connector_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_slot(score: float) -> str:
    """Names the band a connector slot score falls in."""
    if score < 8.8:
        return "elevated"
    if score < 54.7:
        return "low"
    if score < 73.8:
        return "ok"
    if score < 86.0:
        return "medium"
    return "watch"


def probe_connector_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
