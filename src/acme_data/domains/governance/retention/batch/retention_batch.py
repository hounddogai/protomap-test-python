"""Retention batches: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.cycle.access_request_bundle import AccessRequestBundle
from acme_data.domains.governance.access_request.cycle.access_request_cycle import classify_access_request_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RetentionBatchStatus(StrEnum):
    """Where a retention batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RetentionBatch:
    """The record of a retention batch and its current status."""

    code: str
    title: str
    owner_team: str
    ratio: float
    updated_at: int
    status: RetentionBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RetentionBatchStatus) -> bool:
        match self.status:
            case RetentionBatchStatus.DRAFT:
                match next_:
                    case RetentionBatchStatus.ACTIVE | RetentionBatchStatus.SUSPENDED:
                        return True
                return False
            case RetentionBatchStatus.PENDING:
                return next_ == RetentionBatchStatus.ACTIVE or next_ == RetentionBatchStatus.SUSPENDED
            case RetentionBatchStatus.ACTIVE:
                return next_ == RetentionBatchStatus.SUSPENDED or next_ == RetentionBatchStatus.CLOSED
            case RetentionBatchStatus.SUSPENDED:
                return next_ == RetentionBatchStatus.CLOSED
        return False

    def move_to(self, next_: RetentionBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_volume(self) -> float:
        return round(self.ratio - float(self.updated_at), 2)

    def copy(self) -> RetentionBatch:
        return RetentionBatch(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            ratio=self.ratio,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_retention_batch(code: str, title: str) -> RetentionBatch:
    """Starts a retention batch in status draft."""
    return RetentionBatch(
        code=code,
        title=title,
        owner_team="",
        ratio=0.0,
        updated_at=0,
        status=RetentionBatchStatus.DRAFT,
    )


class RetentionBatchRule(Protocol):
    """A rule a retention batch must pass. Check returns its problems, or none."""

    def check(self, item: RetentionBatch) -> list[str]: ...


@dataclass
class RetentionBatchRatioRangeRule:
    min: float
    max: float

    def check(self, item: RetentionBatch) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionBatchCodeLengthRule:
    max_length: int

    def check(self, item: RetentionBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionBatchUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionBatch) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RetentionBatchRequiredTitleRule:
    message: str

    def check(self, item: RetentionBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBatchTitleLengthRule:
    max_length: int

    def check(self, item: RetentionBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionBatchRequiredOwnerTeamRule:
    message: str

    def check(self, item: RetentionBatch) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionBatchValidator:
    """Runs every rule of a retention batch."""

    rules: list[RetentionBatchRule]

    def validate(self, item: RetentionBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_batch_validator() -> RetentionBatchValidator:
    return RetentionBatchValidator(
        rules=[RetentionBatchRatioRangeRule(min=0.8, max=672.7), RetentionBatchCodeLengthRule(max_length=32), RetentionBatchUpdatedAtRangeRule(min=16, max=3600), RetentionBatchRequiredTitleRule(message="retention batch needs a value"), RetentionBatchTitleLengthRule(max_length=64), RetentionBatchRequiredOwnerTeamRule(message="retention batch needs an entry")],
    )


class RetentionBatchStore(Protocol):
    """Keeps retention batches by code."""

    def find(self, code: str) -> RetentionBatch | None: ...

    def save(self, item: RetentionBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionBatch]: ...


@dataclass
class MemoryRetentionBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionBatch]
    order: list[str]

    def find(self, code: str) -> RetentionBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionBatch) -> None:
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

    def list(self) -> list[RetentionBatch]:
        out: list[RetentionBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_batch_store() -> RetentionBatchStore:
    return MemoryRetentionBatchStore(items={}, order=[])


@dataclass
class CachedRetentionBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionBatchStore
    entries: dict[str, RetentionBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionBatch]:
        return self.inner.list()


def new_cached_retention_batch_store(
    inner: MemoryRetentionBatchStore,
    ttl: int,
    clock: Clock,
) -> RetentionBatchStore:
    return CachedRetentionBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionBatchQuery:
    """Selects retention batches. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionBatch]) -> list[RetentionBatch]:
        matched: list[RetentionBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_batches(store: RetentionBatchStore, query: RetentionBatchQuery) -> list[RetentionBatch]:
    return query.apply(store.list())


class RetentionBatchStep(Protocol):
    """One step of the retention batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionBatch, value: float) -> float: ...


@dataclass
class FlaggedRetentionBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRetentionBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionBatchUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class OwnerTeamRetentionBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRetentionBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRetentionBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RetentionBatchEngine:
    """Runs the retention batch steps in order and keeps a trace of each."""

    steps: list[RetentionBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionBatch) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_batch_engine(flags: Registry) -> RetentionBatchEngine:
    return RetentionBatchEngine(
        steps=[FlaggedRetentionBatchAdjuster(flags=flags, flag="retention-batch-pending", percent=6.7), TieredRetentionBatchAdjuster(bounds=[5905.0, 6631.0], rates=[0.98, 1.12]), RetentionBatchUpdatedAtOffsetAdjuster(weight=0.91), OwnerTeamRetentionBatchAdjuster(factors={"online": 1.06, "east": 0.73, "north": 1.32}), PercentRetentionBatchAdjuster(percent=1.1), RoundingRetentionBatchAdjuster(step=0.25)],
        trace=[],
        floor=1.9,
        ceiling=17182.3,
    )


@dataclass
class RetentionBatchDesk:
    """Moves retention batches through their life cycle and keeps a journal of what it did."""

    store: RetentionBatchStore
    validator: RetentionBatchValidator
    clock: Clock
    journal: list[str]
    engine: RetentionBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention batch {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_batch_desk(store: RetentionBatchStore, clock: Clock, flags: Registry) -> RetentionBatchDesk:
    return RetentionBatchDesk(
        store=store,
        validator=default_retention_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_batch_engine(flags),
    )


def normalize_retention_batch_code(code: str) -> str:
    """Puts a retention batch code in its canonical RB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RB-"):
        return clean
    return f"RB-{clean.replace(' ', '-')}"


def retention_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11827.0:
            break
        spent += amount
        accepted += 1
    return accepted


def retention_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_retention_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_access_request_bundles_for_batch(items: list[AccessRequestBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_retention_batches_from_bundle(items: list[AccessRequestBundle]) -> list[RetentionBatch]:
    out: list[RetentionBatch] = []
    for item in items:
        derived = new_retention_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_retention_batch(item: RetentionBatch) -> str:
    return classify_access_request_cycle(item.adjusted_volume())
