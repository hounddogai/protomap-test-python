"""Lenient schema slots: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientSchemaSlotStatus(StrEnum):
    """Where a lenient schema slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientSchemaSlot:
    """A lenient schema slot as the schema team keeps it."""

    code: str
    title: str
    expires_at: int
    visible: bool
    ends_at: int
    summary: str
    channel: str
    attempts: int
    cost: float
    status: LenientSchemaSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaSlotStatus) -> bool:
        match self.status:
            case LenientSchemaSlotStatus.NEW:
                match next_:
                    case LenientSchemaSlotStatus.QUEUED | LenientSchemaSlotStatus.DONE:
                        return True
                return False
            case LenientSchemaSlotStatus.QUEUED:
                match next_:
                    case LenientSchemaSlotStatus.FAILED:
                        return True
                return False
            case LenientSchemaSlotStatus.RUNNING:
                match next_:
                    case LenientSchemaSlotStatus.DONE | LenientSchemaSlotStatus.FAILED:
                        return True
                return False
            case LenientSchemaSlotStatus.DONE:
                return next_ == LenientSchemaSlotStatus.FAILED
        return False

    def move_to(self, next_: LenientSchemaSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) * self.cost, 2)

    def copy(self) -> LenientSchemaSlot:
        return LenientSchemaSlot(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            visible=self.visible,
            ends_at=self.ends_at,
            summary=self.summary,
            channel=self.channel,
            attempts=self.attempts,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_schema_slot(code: str, title: str) -> LenientSchemaSlot:
    """Starts a lenient schema slot in status new."""
    return LenientSchemaSlot(
        code=code,
        title=title,
        expires_at=0,
        visible=False,
        ends_at=0,
        summary="",
        channel="",
        attempts=0,
        cost=0.0,
        status=LenientSchemaSlotStatus.NEW,
    )


class LenientSchemaSlotRule(Protocol):
    """A rule a lenient schema slot must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaSlot) -> list[str]: ...


@dataclass
class LenientSchemaSlotRequiredCodeRule:
    message: str

    def check(self, item: LenientSchemaSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaSlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LenientSchemaSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class LenientSchemaSlotTitleLengthRule:
    max_length: int

    def check(self, item: LenientSchemaSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaSlotSummaryLengthRule:
    max_length: int

    def check(self, item: LenientSchemaSlot) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaSlotValidator:
    """Runs every rule of a lenient schema slot."""

    rules: list[LenientSchemaSlotRule]

    def validate(self, item: LenientSchemaSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSchemaSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_slot_validator() -> LenientSchemaSlotValidator:
    return LenientSchemaSlotValidator(
        rules=[LenientSchemaSlotRequiredCodeRule(message="lenient schema slot needs an entry"), LenientSchemaSlotAllowedTitleRule(allowed=["legacy", "legacy", "scheduled"]), LenientSchemaSlotTitleLengthRule(max_length=32), LenientSchemaSlotSummaryLengthRule(max_length=1000)],
    )


class LenientSchemaSlotStore(Protocol):
    """Keeps lenient schema slots by code."""

    def find(self, code: str) -> LenientSchemaSlot | None: ...

    def save(self, item: LenientSchemaSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSchemaSlot]: ...


@dataclass
class MemoryLenientSchemaSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSchemaSlot]
    order: list[str]

    def find(self, code: str) -> LenientSchemaSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSchemaSlot) -> None:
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

    def list(self) -> list[LenientSchemaSlot]:
        out: list[LenientSchemaSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schema_slot_store() -> LenientSchemaSlotStore:
    return MemoryLenientSchemaSlotStore(items={}, order=[])


@dataclass
class CachedLenientSchemaSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSchemaSlotStore
    entries: dict[str, LenientSchemaSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSchemaSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSchemaSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSchemaSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSchemaSlot]:
        return self.inner.list()


def new_cached_lenient_schema_slot_store(
    inner: MemoryLenientSchemaSlotStore,
    ttl: int,
    clock: Clock,
) -> LenientSchemaSlotStore:
    return CachedLenientSchemaSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LenientSchemaSlotQuery:
    """Selects lenient schema slots. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSchemaSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSchemaSlot]) -> list[LenientSchemaSlot]:
        matched: list[LenientSchemaSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schema_slots(
    store: LenientSchemaSlotStore,
    query: LenientSchemaSlotQuery,
) -> list[LenientSchemaSlot]:
    return query.apply(store.list())


class LenientSchemaSlotAdjuster(Protocol):
    """One step of the lenient schema slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSchemaSlot, value: float) -> float: ...


@dataclass
class ChannelLenientSchemaSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientSchemaSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientSchemaSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientSchemaSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientSchemaSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientSchemaSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientSchemaSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientSchemaSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSchemaSlotEngine:
    """Runs the lenient schema slot steps in order and keeps a trace of each."""

    steps: list[LenientSchemaSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientSchemaSlot) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LenientSchemaSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_schema_slot_engine(flags: Registry) -> LenientSchemaSlotEngine:
    return LenientSchemaSlotEngine(
        steps=[ChannelLenientSchemaSlotAdjuster(factors={"south": 0.97, "central": 1.35}), RoundingLenientSchemaSlotAdjuster(step=5.0), MinimumLenientSchemaSlotAdjuster(minimum=20.8), FlaggedLenientSchemaSlotAdjuster(flags=flags, flag="lenient-schema-slot-pending", percent=-2.6)],
        trace=[],
        floor=3.4,
        ceiling=47131.6,
    )


@dataclass
class LenientSchemaSlotDesk:
    """Moves lenient schema slots through their life cycle and keeps a journal of what it did."""

    store: LenientSchemaSlotStore
    validator: LenientSchemaSlotValidator
    clock: Clock
    journal: list[str]
    engine: LenientSchemaSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientSchemaSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientSchemaSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_schema_slot_desk(
    store: LenientSchemaSlotStore,
    clock: Clock,
    flags: Registry,
) -> LenientSchemaSlotDesk:
    return LenientSchemaSlotDesk(
        store=store,
        validator=default_lenient_schema_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_schema_slot_engine(flags),
    )


def merge_lenient_schema_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_schema_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99080.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99080.0:
            break
        spent += amount
        accepted += 1
    return accepted
