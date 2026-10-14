"""Check run slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CheckRunSlotStatus(StrEnum):
    """Where a check run slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunSlot:
    """One check run slot, with what the planners need to act on it."""

    code: str
    name: str
    created_at: int
    budget: float
    drift: float
    quantity: int
    limit: int
    revision: int
    channel: str
    schema_version: int
    status: CheckRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunSlotStatus) -> bool:
        match self.status:
            case CheckRunSlotStatus.IDLE:
                return next_ == CheckRunSlotStatus.WARMING
            case CheckRunSlotStatus.WARMING:
                return next_ == CheckRunSlotStatus.READY
            case CheckRunSlotStatus.READY:
                return next_ == CheckRunSlotStatus.DRAINING or next_ == CheckRunSlotStatus.STOPPED
            case CheckRunSlotStatus.DRAINING:
                match next_:
                    case CheckRunSlotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.schema_version) - float(self.quantity), 2)

    def copy(self) -> CheckRunSlot:
        return CheckRunSlot(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            budget=self.budget,
            drift=self.drift,
            quantity=self.quantity,
            limit=self.limit,
            revision=self.revision,
            channel=self.channel,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_check_run_slot(code: str, name: str) -> CheckRunSlot:
    """Starts a check run slot in status idle."""
    return CheckRunSlot(
        code=code,
        name=name,
        created_at=0,
        budget=0.0,
        drift=0.0,
        quantity=0,
        limit=0,
        revision=0,
        channel="",
        schema_version=0,
        status=CheckRunSlotStatus.IDLE,
    )


class CheckRunSlotRule(Protocol):
    """A rule a check run slot must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunSlot) -> list[str]: ...


@dataclass
class CheckRunSlotNameLengthRule:
    max_length: int

    def check(self, item: CheckRunSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunSlot) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunSlotAllowedChannelRule:
    allowed: list[str]

    def check(self, item: CheckRunSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class CheckRunSlotCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunSlot) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunSlotValidator:
    """Runs every rule of a check run slot."""

    rules: list[CheckRunSlotRule]

    def validate(self, item: CheckRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_slot_validator() -> CheckRunSlotValidator:
    return CheckRunSlotValidator(
        rules=[CheckRunSlotNameLengthRule(max_length=80), CheckRunSlotQuantityRangeRule(min=1000, max=1000), CheckRunSlotAllowedChannelRule(allowed=["scheduled", "lenient", "lenient"]), CheckRunSlotCreatedAtRangeRule(min=80, max=1000)],
    )


class CheckRunSlotStore(Protocol):
    """Keeps check run slots by code."""

    def find(self, code: str) -> CheckRunSlot | None: ...

    def save(self, item: CheckRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunSlot]: ...


@dataclass
class MemoryCheckRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunSlot]
    order: list[str]

    def find(self, code: str) -> CheckRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunSlot) -> None:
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

    def list(self) -> list[CheckRunSlot]:
        out: list[CheckRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_slot_store() -> CheckRunSlotStore:
    return MemoryCheckRunSlotStore(items={}, order=[])


@dataclass
class CachedCheckRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunSlotStore
    entries: dict[str, CheckRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunSlot]:
        return self.inner.list()


def new_cached_check_run_slot_store(inner: MemoryCheckRunSlotStore, ttl: int, clock: Clock) -> CheckRunSlotStore:
    return CachedCheckRunSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunSlotQuery:
    """Selects check run slots. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunSlot]) -> list[CheckRunSlot]:
        matched: list[CheckRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_slots(store: CheckRunSlotStore, query: CheckRunSlotQuery) -> list[CheckRunSlot]:
    return query.apply(store.list())


class CheckRunSlotModifier(Protocol):
    """One step of the check run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunSlot, value: float) -> float: ...


@dataclass
class ChannelCheckRunSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CheckRunSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunSlotSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CheckRunSlot, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class PercentCheckRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunSlotEngine:
    """Runs the check run slot steps in order and keeps a trace of each."""

    steps: list[CheckRunSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunSlot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[CheckRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_slot_engine() -> CheckRunSlotEngine:
    return CheckRunSlotEngine(
        steps=[ChannelCheckRunSlotAdjuster(factors={"central": 1.15, "retail": 1.06, "south": 0.9}), CheckRunSlotSchemaVersionOffsetAdjuster(weight=1.28), PercentCheckRunSlotAdjuster(percent=-4.6)],
        trace=[],
        floor=0.4,
        ceiling=62954.9,
    )


@dataclass
class CheckRunSlotView:
    """How screens and exports show a check run slot."""

    code: str
    name: str
    created_at: str
    budget: str
    drift: str
    quantity: str
    limit: str
    revision_text: str
    channel_text: str
    schema_version_text: str
    status_label: str


def to_check_run_slot_view(item: CheckRunSlot) -> CheckRunSlotView:
    return CheckRunSlotView(
        code=item.code,
        name=item.name,
        created_at=str(item.created_at),
        budget=format(item.budget, ".2f"),
        drift=format(item.drift, ".2f"),
        quantity=str(item.quantity),
        limit=str(item.limit),
        revision_text=str(item.revision),
        channel_text=item.channel,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_slot_views(items: list[CheckRunSlot]) -> list[CheckRunSlotView]:
    views: list[CheckRunSlotView] = []
    for item in items:
        views.append(to_check_run_slot_view(item))
    return views


def sum_check_run_slot_view(view: CheckRunSlotView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_budget = float(view.budget)
    parsed_drift = float(view.drift)
    return float(parsed_created_at) + parsed_budget + parsed_drift


@dataclass
class CheckRunSlotService:
    """Moves check run slots through their life cycle and keeps a journal of what it did."""

    store: CheckRunSlotStore
    validator: CheckRunSlotValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_check_run_slot_service(store: CheckRunSlotStore, clock: Clock) -> CheckRunSlotService:
    return CheckRunSlotService(
        store=store,
        validator=default_check_run_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_slot_engine(),
    )


def merge_check_run_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
