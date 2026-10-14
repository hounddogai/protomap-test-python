"""Fallback incident slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class FallbackIncidentSlotStatus(StrEnum):
    """Where a fallback incident slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackIncidentSlot:
    """The record of a fallback incident slot and its current status."""

    code: str
    label: str
    timezone: str
    sequence: int
    score: float
    bytes_scanned: int
    name: str
    status: FallbackIncidentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIncidentSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackIncidentSlotStatus) -> bool:
        match self.status:
            case FallbackIncidentSlotStatus.NEW:
                return next_ == FallbackIncidentSlotStatus.QUEUED or next_ == FallbackIncidentSlotStatus.RUNNING
            case FallbackIncidentSlotStatus.QUEUED:
                return next_ == FallbackIncidentSlotStatus.DONE or next_ == FallbackIncidentSlotStatus.FAILED
            case FallbackIncidentSlotStatus.RUNNING:
                match next_:
                    case FallbackIncidentSlotStatus.DONE:
                        return True
                return False
            case FallbackIncidentSlotStatus.DONE:
                return next_ == FallbackIncidentSlotStatus.FAILED
        return False

    def move_to(self, next_: FallbackIncidentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback incident slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback incident slot'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.sequence), 2)

    def copy(self) -> FallbackIncidentSlot:
        return FallbackIncidentSlot(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            sequence=self.sequence,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_incident_slot(code: str, label: str) -> FallbackIncidentSlot:
    """Starts a fallback incident slot in status new."""
    return FallbackIncidentSlot(
        code=code,
        label=label,
        timezone="",
        sequence=0,
        score=0.0,
        bytes_scanned=0,
        name="",
        status=FallbackIncidentSlotStatus.NEW,
    )


class FallbackIncidentSlotRule(Protocol):
    """A rule a fallback incident slot must pass. Check returns its problems, or none."""

    def check(self, item: FallbackIncidentSlot) -> list[str]: ...


@dataclass
class FallbackIncidentSlotRequiredLabelRule:
    message: str

    def check(self, item: FallbackIncidentSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentSlotRequiredCodeRule:
    message: str

    def check(self, item: FallbackIncidentSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentSlotRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackIncidentSlot) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentSlotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIncidentSlot) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackIncidentSlotRequiredNameRule:
    message: str

    def check(self, item: FallbackIncidentSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentSlotValidator:
    """Runs every rule of a fallback incident slot."""

    rules: list[FallbackIncidentSlotRule]

    def validate(self, item: FallbackIncidentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackIncidentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackIncidentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_incident_slot_validator() -> FallbackIncidentSlotValidator:
    return FallbackIncidentSlotValidator(
        rules=[FallbackIncidentSlotRequiredLabelRule(message="fallback incident slot needs a value"), FallbackIncidentSlotRequiredCodeRule(message="fallback incident slot needs an entry"), FallbackIncidentSlotRequiredTimezoneRule(message="fallback incident slot needs this field"), FallbackIncidentSlotBytesScannedRangeRule(min=64, max=80), FallbackIncidentSlotRequiredNameRule(message="fallback incident slot needs a value")],
    )


class FallbackIncidentSlotStore(Protocol):
    """Keeps fallback incident slots by code."""

    def find(self, code: str) -> FallbackIncidentSlot | None: ...

    def save(self, item: FallbackIncidentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackIncidentSlot]: ...


@dataclass
class MemoryFallbackIncidentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackIncidentSlot]
    order: list[str]

    def find(self, code: str) -> FallbackIncidentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackIncidentSlot) -> None:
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

    def list(self) -> list[FallbackIncidentSlot]:
        out: list[FallbackIncidentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_incident_slot_store() -> FallbackIncidentSlotStore:
    return MemoryFallbackIncidentSlotStore(items={}, order=[])


@dataclass
class CachedFallbackIncidentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackIncidentSlotStore
    entries: dict[str, FallbackIncidentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackIncidentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackIncidentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackIncidentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackIncidentSlot]:
        return self.inner.list()


def new_cached_fallback_incident_slot_store(
    inner: MemoryFallbackIncidentSlotStore,
    ttl: int,
    clock: Clock,
) -> FallbackIncidentSlotStore:
    return CachedFallbackIncidentSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackIncidentSlotQuery:
    """Selects fallback incident slots. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackIncidentSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackIncidentSlot]) -> list[FallbackIncidentSlot]:
        matched: list[FallbackIncidentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_incident_slots(
    store: FallbackIncidentSlotStore,
    query: FallbackIncidentSlotQuery,
) -> list[FallbackIncidentSlot]:
    return query.apply(store.list())


class FallbackIncidentSlotFactor(Protocol):
    """One step of the fallback incident slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float: ...


@dataclass
class PercentFallbackIncidentSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackIncidentSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackIncidentSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackIncidentSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelFallbackIncidentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackIncidentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackIncidentSlotEngine:
    """Runs the fallback incident slot steps in order and keeps a trace of each."""

    steps: list[FallbackIncidentSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackIncidentSlot) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackIncidentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_incident_slot_engine(flags: Registry) -> FallbackIncidentSlotEngine:
    return FallbackIncidentSlotEngine(
        steps=[PercentFallbackIncidentSlotAdjuster(percent=7.4), FlaggedFallbackIncidentSlotAdjuster(flags=flags, flag="fallback-incident-slot-regional", percent=-4.2), TieredFallbackIncidentSlotAdjuster(bounds=[1521.0, 6762.0], rates=[0.85, 0.81]), CapFallbackIncidentSlotAdjuster(cap=43040.0), LabelFallbackIncidentSlotAdjuster(factors={"east": 1.24, "central": 1.39, "north": 0.86})],
        trace=[],
        floor=3.8,
        ceiling=24629.2,
    )


@dataclass
class FallbackIncidentSlotView:
    """How screens and exports show a fallback incident slot."""

    code_text: str
    label: str
    timezone: str
    sequence_text: str
    score_text: str
    bytes_scanned: str
    name: str
    status_label: str


def to_fallback_incident_slot_view(item: FallbackIncidentSlot) -> FallbackIncidentSlotView:
    return FallbackIncidentSlotView(
        code_text=truncate(item.code, 40),
        label=item.label,
        timezone=item.timezone,
        sequence_text=str(item.sequence),
        score_text=format(item.score, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_incident_slot_views(items: list[FallbackIncidentSlot]) -> list[FallbackIncidentSlotView]:
    views: list[FallbackIncidentSlotView] = []
    for item in items:
        views.append(to_fallback_incident_slot_view(item))
    return views


def sum_fallback_incident_slot_view(view: FallbackIncidentSlotView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_score = float(view.score_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_sequence) + parsed_score + float(parsed_bytes_scanned)


@dataclass
class FallbackIncidentSlotManager:
    """Moves fallback incident slots through their life cycle and keeps a journal of what it did."""

    store: FallbackIncidentSlotStore
    validator: FallbackIncidentSlotValidator
    clock: Clock
    journal: list[str]
    engine: FallbackIncidentSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackIncidentSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackIncidentSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident slot {code} not found")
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


def new_fallback_incident_slot_manager(
    store: FallbackIncidentSlotStore,
    clock: Clock,
    flags: Registry,
) -> FallbackIncidentSlotManager:
    return FallbackIncidentSlotManager(
        store=store,
        validator=default_fallback_incident_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_incident_slot_engine(flags),
    )


def fallback_incident_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_fallback_incident_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
