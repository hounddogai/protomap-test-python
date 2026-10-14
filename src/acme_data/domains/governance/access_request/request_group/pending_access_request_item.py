"""Pending access request items: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingAccessRequestItemStatus(StrEnum):
    """Where a pending access request item is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingAccessRequestItem:
    """The record of a pending access request item and its current status."""

    code: str
    label: str
    tags: list[str]
    maximum: float
    partition: str
    starts_at: int
    timezone: str
    status: PendingAccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAccessRequestItemStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingAccessRequestItemStatus) -> bool:
        match self.status:
            case PendingAccessRequestItemStatus.CREATED:
                return next_ == PendingAccessRequestItemStatus.RETIRED
            case PendingAccessRequestItemStatus.VALIDATED:
                match next_:
                    case PendingAccessRequestItemStatus.PUBLISHED:
                        return True
                return False
            case PendingAccessRequestItemStatus.PUBLISHED:
                match next_:
                    case PendingAccessRequestItemStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.maximum * float(self.starts_at), 2)

    def copy(self) -> PendingAccessRequestItem:
        return PendingAccessRequestItem(
            code=self.code,
            label=self.label,
            tags=self.tags,
            maximum=self.maximum,
            partition=self.partition,
            starts_at=self.starts_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_access_request_item(code: str, label: str) -> PendingAccessRequestItem:
    """Starts a pending access request item in status created."""
    return PendingAccessRequestItem(
        code=code,
        label=label,
        tags=[],
        maximum=0.0,
        partition="",
        starts_at=0,
        timezone="",
        status=PendingAccessRequestItemStatus.CREATED,
    )


class PendingAccessRequestItemRule(Protocol):
    """A rule a pending access request item must pass. Check returns its problems, or none."""

    def check(self, item: PendingAccessRequestItem) -> list[str]: ...


@dataclass
class PendingAccessRequestItemCodeLengthRule:
    max_length: int

    def check(self, item: PendingAccessRequestItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAccessRequestItemRequiredPartitionRule:
    message: str

    def check(self, item: PendingAccessRequestItem) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAccessRequestItemStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingAccessRequestItem) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class PendingAccessRequestItemValidator:
    """Runs every rule of a pending access request item."""

    rules: list[PendingAccessRequestItemRule]

    def validate(self, item: PendingAccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_access_request_item_validator() -> PendingAccessRequestItemValidator:
    return PendingAccessRequestItemValidator(
        rules=[PendingAccessRequestItemCodeLengthRule(max_length=3600), PendingAccessRequestItemRequiredPartitionRule(message="pending access request item needs a value"), PendingAccessRequestItemStartsAtRangeRule(min=32, max=120)],
    )


class PendingAccessRequestItemStore(Protocol):
    """Keeps pending access request items by code."""

    def find(self, code: str) -> PendingAccessRequestItem | None: ...

    def save(self, item: PendingAccessRequestItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAccessRequestItem]: ...


@dataclass
class MemoryPendingAccessRequestItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAccessRequestItem]
    order: list[str]

    def find(self, code: str) -> PendingAccessRequestItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAccessRequestItem) -> None:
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

    def list(self) -> list[PendingAccessRequestItem]:
        out: list[PendingAccessRequestItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_access_request_item_store() -> PendingAccessRequestItemStore:
    return MemoryPendingAccessRequestItemStore(items={}, order=[])


@dataclass
class CachedPendingAccessRequestItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAccessRequestItemStore
    entries: dict[str, PendingAccessRequestItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAccessRequestItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAccessRequestItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAccessRequestItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAccessRequestItem]:
        return self.inner.list()


def new_cached_pending_access_request_item_store(
    inner: MemoryPendingAccessRequestItemStore,
    ttl: int,
    clock: Clock,
) -> PendingAccessRequestItemStore:
    return CachedPendingAccessRequestItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAccessRequestItemQuery:
    """Selects pending access request items. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAccessRequestItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAccessRequestItem]) -> list[PendingAccessRequestItem]:
        matched: list[PendingAccessRequestItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_access_request_items(
    store: PendingAccessRequestItemStore,
    query: PendingAccessRequestItemQuery,
) -> list[PendingAccessRequestItem]:
    return query.apply(store.list())


class PendingAccessRequestItemStep(Protocol):
    """One step of the pending access request item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float: ...


@dataclass
class MinimumPendingAccessRequestItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingAccessRequestItemMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredPendingAccessRequestItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingAccessRequestItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelPendingAccessRequestItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingAccessRequestItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingAccessRequestItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingAccessRequestItemEngine:
    """Runs the pending access request item steps in order and keeps a trace of each."""

    steps: list[PendingAccessRequestItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingAccessRequestItem) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[PendingAccessRequestItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_access_request_item_engine() -> PendingAccessRequestItemEngine:
    return PendingAccessRequestItemEngine(
        steps=[MinimumPendingAccessRequestItemAdjuster(minimum=21.8), PendingAccessRequestItemMaximumOffsetAdjuster(weight=1.87), TieredPendingAccessRequestItemAdjuster(bounds=[3835.0, 5736.0, 9283.0], rates=[0.95, 1.09, 1.09]), CapPendingAccessRequestItemAdjuster(cap=27628.0), LabelPendingAccessRequestItemAdjuster(factors={"north": 0.98}), PercentPendingAccessRequestItemAdjuster(percent=-18.5)],
        trace=[],
        floor=2.5,
        ceiling=97690.0,
    )


@dataclass
class PendingAccessRequestItemManager:
    """Moves pending access request items through their life cycle and keeps a journal of what it did."""

    store: PendingAccessRequestItemStore
    validator: PendingAccessRequestItemValidator
    clock: Clock
    journal: list[str]
    engine: PendingAccessRequestItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request item {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAccessRequestItemStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAccessRequestItemStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending access request item {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_pending_access_request_item_manager(
    store: PendingAccessRequestItemStore,
    clock: Clock,
) -> PendingAccessRequestItemManager:
    return PendingAccessRequestItemManager(
        store=store,
        validator=default_pending_access_request_item_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_access_request_item_engine(),
    )


def pending_access_request_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_pending_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_access_request_item_code(code: str) -> str:
    """Puts a pending access request item code in its canonical PARI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PARI-"):
        return clean
    return f"PARI-{clean.replace(' ', '-')}"
