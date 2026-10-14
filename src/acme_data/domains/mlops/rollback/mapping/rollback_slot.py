"""Rollback slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollbackSlotStatus(StrEnum):
    """Where a rollback slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollbackSlot:
    """One rollback slot, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    score: float
    budget: float
    quantity: int
    ends_at: int
    active: bool
    tags: list[str]
    segment: str
    status: RollbackSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollbackSlotStatus) -> bool:
        match self.status:
            case RollbackSlotStatus.NEW:
                return next_ == RollbackSlotStatus.FAILED
            case RollbackSlotStatus.QUEUED:
                match next_:
                    case RollbackSlotStatus.FAILED:
                        return True
                return False
            case RollbackSlotStatus.RUNNING:
                match next_:
                    case RollbackSlotStatus.DONE | RollbackSlotStatus.FAILED:
                        return True
                return False
            case RollbackSlotStatus.DONE:
                match next_:
                    case RollbackSlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.quantity) * self.budget, 2)

    def copy(self) -> RollbackSlot:
        return RollbackSlot(
            code=self.code,
            title=self.title,
            partition=self.partition,
            score=self.score,
            budget=self.budget,
            quantity=self.quantity,
            ends_at=self.ends_at,
            active=self.active,
            tags=self.tags,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rollback_slot(code: str, title: str) -> RollbackSlot:
    """Starts a rollback slot in status new."""
    return RollbackSlot(
        code=code,
        title=title,
        partition="",
        score=0.0,
        budget=0.0,
        quantity=0,
        ends_at=0,
        active=False,
        tags=[],
        segment="",
        status=RollbackSlotStatus.NEW,
    )


class RollbackSlotRule(Protocol):
    """A rule a rollback slot must pass. Check returns its problems, or none."""

    def check(self, item: RollbackSlot) -> list[str]: ...


@dataclass
class RollbackSlotRequiredTitleRule:
    message: str

    def check(self, item: RollbackSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackSlotScoreRangeRule:
    min: float
    max: float

    def check(self, item: RollbackSlot) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RollbackSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class RollbackSlotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollbackSlot) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackSlotValidator:
    """Runs every rule of a rollback slot."""

    rules: list[RollbackSlotRule]

    def validate(self, item: RollbackSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_slot_validator() -> RollbackSlotValidator:
    return RollbackSlotValidator(
        rules=[RollbackSlotRequiredTitleRule(message="rollback slot needs this field"), RollbackSlotScoreRangeRule(min=3.1, max=1677.4), RollbackSlotAllowedCodeRule(allowed=["seasonal", "adaptive"]), RollbackSlotEndsAtRangeRule(min=32, max=32)],
    )


class RollbackSlotStore(Protocol):
    """Keeps rollback slots by code."""

    def find(self, code: str) -> RollbackSlot | None: ...

    def save(self, item: RollbackSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackSlot]: ...


@dataclass
class MemoryRollbackSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackSlot]
    order: list[str]

    def find(self, code: str) -> RollbackSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackSlot) -> None:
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

    def list(self) -> list[RollbackSlot]:
        out: list[RollbackSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_slot_store() -> RollbackSlotStore:
    return MemoryRollbackSlotStore(items={}, order=[])


@dataclass
class CachedRollbackSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackSlotStore
    entries: dict[str, RollbackSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackSlot]:
        return self.inner.list()


def new_cached_rollback_slot_store(inner: MemoryRollbackSlotStore, ttl: int, clock: Clock) -> RollbackSlotStore:
    return CachedRollbackSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackSlotQuery:
    """Selects rollback slots. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackSlot]) -> list[RollbackSlot]:
        matched: list[RollbackSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_slots(store: RollbackSlotStore, query: RollbackSlotQuery) -> list[RollbackSlot]:
    return query.apply(store.list())


class RollbackSlotAdjuster(Protocol):
    """One step of the rollback slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackSlot, value: float) -> float: ...


@dataclass
class MinimumRollbackSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentRollbackSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollbackSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollbackSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackSlotEngine:
    """Runs the rollback slot steps in order and keeps a trace of each."""

    steps: list[RollbackSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollbackSlot) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rollback_slot_engine() -> RollbackSlotEngine:
    return RollbackSlotEngine(
        steps=[MinimumRollbackSlotAdjuster(minimum=27.2), SegmentRollbackSlotAdjuster(factors={"central": 0.82, "north": 1.14}), TieredRollbackSlotAdjuster(bounds=[7780.0, 9654.0], rates=[0.88, 1.2])],
        trace=[],
        floor=0.1,
        ceiling=47988.5,
    )


@dataclass
class RollbackSlotView:
    """How screens and exports show a rollback slot."""

    code: str
    title: str
    partition: str
    score: str
    budget: str
    quantity_text: str
    ends_at_text: str
    active_text: str
    segment: str
    status_label: str


def to_rollback_slot_view(item: RollbackSlot) -> RollbackSlotView:
    return RollbackSlotView(
        code=item.code,
        title=item.title,
        partition=truncate(item.partition, 40),
        score=format(item.score, ".2f"),
        budget=format(item.budget, ".2f"),
        quantity_text=str(item.quantity),
        ends_at_text=str(item.ends_at),
        active_text=f"{item.active}",
        segment=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_slot_views(items: list[RollbackSlot]) -> list[RollbackSlotView]:
    views: list[RollbackSlotView] = []
    for item in items:
        views.append(to_rollback_slot_view(item))
    return views


def sum_rollback_slot_view(view: RollbackSlotView) -> float:
    parsed_score = float(view.score)
    parsed_budget = float(view.budget)
    parsed_quantity = int(view.quantity_text)
    return parsed_score + parsed_budget + float(parsed_quantity)


@dataclass
class RollbackSlotWorkflow:
    """Moves rollback slots through their life cycle and keeps a journal of what it did."""

    store: RollbackSlotStore
    validator: RollbackSlotValidator
    clock: Clock
    journal: list[str]
    engine: RollbackSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback slot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rollback_slot_workflow(store: RollbackSlotStore, clock: Clock) -> RollbackSlotWorkflow:
    return RollbackSlotWorkflow(
        store=store,
        validator=default_rollback_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_slot_engine(),
    )


def probe_rollback_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rollback_slot_code(code: str) -> str:
    """Puts a rollback slot code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"


def rollback_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_rollback_slot(score: float) -> str:
    """Names the band a rollback slot score falls in."""
    if score < 44.9:
        return "high"
    if score < 62.5:
        return "critical"
    if score < 86.9:
        return "minimal"
    if score < 92.2:
        return "ok"
    return "low"
