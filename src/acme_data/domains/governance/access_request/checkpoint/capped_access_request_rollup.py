"""Capped access request rollups: the record, its validation rules, stores, calculation, and policies."""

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


class CappedAccessRequestRollupStatus(StrEnum):
    """Where a capped access request rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedAccessRequestRollup:
    """A capped access request rollup as the access request team keeps it."""

    code: str
    title: str
    currency: str
    created_at: int
    category: str
    source: str
    revision: int
    column: str
    status: CappedAccessRequestRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAccessRequestRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedAccessRequestRollupStatus) -> bool:
        match self.status:
            case CappedAccessRequestRollupStatus.IDLE:
                return next_ == CappedAccessRequestRollupStatus.READY or next_ == CappedAccessRequestRollupStatus.STOPPED
            case CappedAccessRequestRollupStatus.WARMING:
                return next_ == CappedAccessRequestRollupStatus.READY or next_ == CappedAccessRequestRollupStatus.DRAINING
            case CappedAccessRequestRollupStatus.READY:
                return next_ == CappedAccessRequestRollupStatus.DRAINING or next_ == CappedAccessRequestRollupStatus.STOPPED
            case CappedAccessRequestRollupStatus.DRAINING:
                match next_:
                    case CappedAccessRequestRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAccessRequestRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped access request rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.created_at) * float(self.revision), 2)

    def copy(self) -> CappedAccessRequestRollup:
        return CappedAccessRequestRollup(
            code=self.code,
            title=self.title,
            currency=self.currency,
            created_at=self.created_at,
            category=self.category,
            source=self.source,
            revision=self.revision,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_access_request_rollup(code: str, title: str) -> CappedAccessRequestRollup:
    """Starts a capped access request rollup in status idle."""
    return CappedAccessRequestRollup(
        code=code,
        title=title,
        currency="",
        created_at=0,
        category="",
        source="",
        revision=0,
        column="",
        status=CappedAccessRequestRollupStatus.IDLE,
    )


class CappedAccessRequestRollupRule(Protocol):
    """A rule a capped access request rollup must pass. Check returns its problems, or none."""

    def check(self, item: CappedAccessRequestRollup) -> list[str]: ...


@dataclass
class CappedAccessRequestRollupRequiredCodeRule:
    message: str

    def check(self, item: CappedAccessRequestRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAccessRequestRollupRequiredCategoryRule:
    message: str

    def check(self, item: CappedAccessRequestRollup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAccessRequestRollupRequiredCurrencyRule:
    message: str

    def check(self, item: CappedAccessRequestRollup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAccessRequestRollupAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: CappedAccessRequestRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is expired"]
        return []


@dataclass
class CappedAccessRequestRollupTitleLengthRule:
    max_length: int

    def check(self, item: CappedAccessRequestRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAccessRequestRollupValidator:
    """Runs every rule of a capped access request rollup."""

    rules: list[CappedAccessRequestRollupRule]

    def validate(self, item: CappedAccessRequestRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAccessRequestRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAccessRequestRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_access_request_rollup_validator() -> CappedAccessRequestRollupValidator:
    return CappedAccessRequestRollupValidator(
        rules=[CappedAccessRequestRollupRequiredCodeRule(message="capped access request rollup needs an entry"), CappedAccessRequestRollupRequiredCategoryRule(message="capped access request rollup needs an entry"), CappedAccessRequestRollupRequiredCurrencyRule(message="capped access request rollup needs this field"), CappedAccessRequestRollupAllowedCategoryRule(allowed=[]), CappedAccessRequestRollupTitleLengthRule(max_length=120)],
    )


class CappedAccessRequestRollupStore(Protocol):
    """Keeps capped access request rollups by code."""

    def find(self, code: str) -> CappedAccessRequestRollup | None: ...

    def save(self, item: CappedAccessRequestRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAccessRequestRollup]: ...


@dataclass
class MemoryCappedAccessRequestRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAccessRequestRollup]
    order: list[str]

    def find(self, code: str) -> CappedAccessRequestRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAccessRequestRollup) -> None:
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

    def list(self) -> list[CappedAccessRequestRollup]:
        out: list[CappedAccessRequestRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_access_request_rollup_store() -> CappedAccessRequestRollupStore:
    return MemoryCappedAccessRequestRollupStore(items={}, order=[])


@dataclass
class CachedCappedAccessRequestRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAccessRequestRollupStore
    entries: dict[str, CappedAccessRequestRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAccessRequestRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAccessRequestRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAccessRequestRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAccessRequestRollup]:
        return self.inner.list()


def new_cached_capped_access_request_rollup_store(
    inner: MemoryCappedAccessRequestRollupStore,
    ttl: int,
    clock: Clock,
) -> CappedAccessRequestRollupStore:
    return CachedCappedAccessRequestRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAccessRequestRollupQuery:
    """Selects capped access request rollups. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAccessRequestRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAccessRequestRollup]) -> list[CappedAccessRequestRollup]:
        matched: list[CappedAccessRequestRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_access_request_rollups(
    store: CappedAccessRequestRollupStore,
    query: CappedAccessRequestRollupQuery,
) -> list[CappedAccessRequestRollup]:
    return query.apply(store.list())


class CappedAccessRequestRollupModifier(Protocol):
    """One step of the capped access request rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float: ...


@dataclass
class MinimumCappedAccessRequestRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedAccessRequestRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedAccessRequestRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryCappedAccessRequestRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedAccessRequestRollupRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: CappedAccessRequestRollup, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CappedAccessRequestRollupEngine:
    """Runs the capped access request rollup steps in order and keeps a trace of each."""

    steps: list[CappedAccessRequestRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedAccessRequestRollup) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[CappedAccessRequestRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_access_request_rollup_engine() -> CappedAccessRequestRollupEngine:
    return CappedAccessRequestRollupEngine(
        steps=[MinimumCappedAccessRequestRollupAdjuster(minimum=1.7), TieredCappedAccessRequestRollupAdjuster(bounds=[4970.0, 7559.0, 8095.0, 9568.0], rates=[0.9, 0.99, 0.9, 1.0]), RoundingCappedAccessRequestRollupAdjuster(step=0.25), CategoryCappedAccessRequestRollupAdjuster(factors={"south": 1.24, "north": 1.37}), CappedAccessRequestRollupRevisionOffsetAdjuster(weight=1.08)],
        trace=[],
        floor=0.3,
        ceiling=20011.2,
    )


def capped_access_request_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_capped_access_request_rollup_code(code: str) -> str:
    """Puts a capped access request rollup code in its canonical CARR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CARR-"):
        return clean
    return f"CARR-{clean.replace(' ', '-')}"


def probe_capped_access_request_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-access-request-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
