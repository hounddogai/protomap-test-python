"""Capped notebook tiers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedNotebookTierStatus(StrEnum):
    """Where a capped notebook tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedNotebookTier:
    """The record of a capped notebook tier and its current status."""

    code: str
    label: str
    created_at: int
    source: str
    feature_name: str
    floor_value: float
    priority: int
    row_count: int
    status: CappedNotebookTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedNotebookTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedNotebookTierStatus) -> bool:
        match self.status:
            case CappedNotebookTierStatus.NEW:
                return next_ == CappedNotebookTierStatus.QUEUED or next_ == CappedNotebookTierStatus.RUNNING
            case CappedNotebookTierStatus.QUEUED:
                match next_:
                    case CappedNotebookTierStatus.RUNNING | CappedNotebookTierStatus.FAILED:
                        return True
                return False
            case CappedNotebookTierStatus.RUNNING:
                return next_ == CappedNotebookTierStatus.DONE
            case CappedNotebookTierStatus.DONE:
                match next_:
                    case CappedNotebookTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedNotebookTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped notebook tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(self.floor_value * float(self.created_at), 2)

    def copy(self) -> CappedNotebookTier:
        return CappedNotebookTier(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            source=self.source,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            priority=self.priority,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_capped_notebook_tier(code: str, label: str) -> CappedNotebookTier:
    """Starts a capped notebook tier in status new."""
    return CappedNotebookTier(
        code=code,
        label=label,
        created_at=0,
        source="",
        feature_name="",
        floor_value=0.0,
        priority=0,
        row_count=0,
        status=CappedNotebookTierStatus.NEW,
    )


class CappedNotebookTierRule(Protocol):
    """A rule a capped notebook tier must pass. Check returns its problems, or none."""

    def check(self, item: CappedNotebookTier) -> list[str]: ...


@dataclass
class CappedNotebookTierRequiredSourceRule:
    message: str

    def check(self, item: CappedNotebookTier) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookTierCodeLengthRule:
    max_length: int

    def check(self, item: CappedNotebookTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedNotebookTierRequiredCodeRule:
    message: str

    def check(self, item: CappedNotebookTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookTierRequiredLabelRule:
    message: str

    def check(self, item: CappedNotebookTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedNotebookTierValidator:
    """Runs every rule of a capped notebook tier."""

    rules: list[CappedNotebookTierRule]

    def validate(self, item: CappedNotebookTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedNotebookTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedNotebookTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_notebook_tier_validator() -> CappedNotebookTierValidator:
    return CappedNotebookTierValidator(
        rules=[CappedNotebookTierRequiredSourceRule(message="capped notebook tier needs this field"), CappedNotebookTierCodeLengthRule(max_length=3600), CappedNotebookTierRequiredCodeRule(message="capped notebook tier needs this field"), CappedNotebookTierRequiredLabelRule(message="capped notebook tier needs this field")],
    )


class CappedNotebookTierStore(Protocol):
    """Keeps capped notebook tiers by code."""

    def find(self, code: str) -> CappedNotebookTier | None: ...

    def save(self, item: CappedNotebookTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedNotebookTier]: ...


@dataclass
class MemoryCappedNotebookTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedNotebookTier]
    order: list[str]

    def find(self, code: str) -> CappedNotebookTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedNotebookTier) -> None:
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

    def list(self) -> list[CappedNotebookTier]:
        out: list[CappedNotebookTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_notebook_tier_store() -> CappedNotebookTierStore:
    return MemoryCappedNotebookTierStore(items={}, order=[])


@dataclass
class CachedCappedNotebookTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedNotebookTierStore
    entries: dict[str, CappedNotebookTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedNotebookTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedNotebookTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedNotebookTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedNotebookTier]:
        return self.inner.list()


def new_cached_capped_notebook_tier_store(
    inner: MemoryCappedNotebookTierStore,
    ttl: int,
    clock: Clock,
) -> CappedNotebookTierStore:
    return CachedCappedNotebookTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedNotebookTierQuery:
    """Selects capped notebook tiers. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedNotebookTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedNotebookTier]) -> list[CappedNotebookTier]:
        matched: list[CappedNotebookTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_notebook_tiers(
    store: CappedNotebookTierStore,
    query: CappedNotebookTierQuery,
) -> list[CappedNotebookTier]:
    return query.apply(store.list())


class CappedNotebookTierAdjuster(Protocol):
    """One step of the capped notebook tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedNotebookTier, value: float) -> float: ...


@dataclass
class RoundingCappedNotebookTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedNotebookTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedNotebookTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedNotebookTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedNotebookTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedNotebookTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedNotebookTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedNotebookTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedNotebookTierEngine:
    """Runs the capped notebook tier steps in order and keeps a trace of each."""

    steps: list[CappedNotebookTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedNotebookTier) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CappedNotebookTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_notebook_tier_engine() -> CappedNotebookTierEngine:
    return CappedNotebookTierEngine(
        steps=[RoundingCappedNotebookTierAdjuster(step=0.1), CapCappedNotebookTierAdjuster(cap=30225.0), MinimumCappedNotebookTierAdjuster(minimum=14.5), TieredCappedNotebookTierAdjuster(bounds=[533.0, 7803.0], rates=[1.09, 1.08])],
        trace=[],
        floor=4.6,
        ceiling=39065.6,
    )


@dataclass
class CappedNotebookTierService:
    """Moves capped notebook tiers through their life cycle and keeps a journal of what it did."""

    store: CappedNotebookTierStore
    validator: CappedNotebookTierValidator
    clock: Clock
    journal: list[str]
    engine: CappedNotebookTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedNotebookTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedNotebookTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped notebook tier {code} not found")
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


def new_capped_notebook_tier_service(store: CappedNotebookTierStore, clock: Clock) -> CappedNotebookTierService:
    return CappedNotebookTierService(
        store=store,
        validator=default_capped_notebook_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_notebook_tier_engine(),
    )


def classify_capped_notebook_tier(score: float) -> str:
    """Names the band a capped notebook tier score falls in."""
    if score < 36.9:
        return "ok"
    if score < 80.7:
        return "critical"
    return "low"


def capped_notebook_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35805.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35805.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_notebook_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-notebook-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
