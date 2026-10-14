"""Budget batches: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BudgetBatchStatus(StrEnum):
    """Where a budget batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BudgetBatch:
    """A budget batch as the budget team keeps it."""

    code: str
    name: str
    version: int
    retries: int
    region: str
    sequence: int
    status: BudgetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BudgetBatchStatus) -> bool:
        match self.status:
            case BudgetBatchStatus.PROPOSED:
                match next_:
                    case BudgetBatchStatus.WITHDRAWN:
                        return True
                return False
            case BudgetBatchStatus.APPROVED:
                return next_ == BudgetBatchStatus.WITHDRAWN
            case BudgetBatchStatus.REJECTED:
                match next_:
                    case BudgetBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'budget batch'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.version) + float(self.retries), 2)

    def copy(self) -> BudgetBatch:
        return BudgetBatch(
            code=self.code,
            name=self.name,
            version=self.version,
            retries=self.retries,
            region=self.region,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_budget_batch(code: str, name: str) -> BudgetBatch:
    """Starts a budget batch in status proposed."""
    return BudgetBatch(
        code=code,
        name=name,
        version=0,
        retries=0,
        region="",
        sequence=0,
        status=BudgetBatchStatus.PROPOSED,
    )


class BudgetBatchRule(Protocol):
    """A rule a budget batch must pass. Check returns its problems, or none."""

    def check(self, item: BudgetBatch) -> list[str]: ...


@dataclass
class BudgetBatchNameLengthRule:
    max_length: int

    def check(self, item: BudgetBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetBatchCodeLengthRule:
    max_length: int

    def check(self, item: BudgetBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetBatchRegionLengthRule:
    max_length: int

    def check(self, item: BudgetBatch) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetBatchAllowedNameRule:
    allowed: list[str]

    def check(self, item: BudgetBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class BudgetBatchRequiredCodeRule:
    message: str

    def check(self, item: BudgetBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetBatchValidator:
    """Runs every rule of a budget batch."""

    rules: list[BudgetBatchRule]

    def validate(self, item: BudgetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_batch_validator() -> BudgetBatchValidator:
    return BudgetBatchValidator(
        rules=[BudgetBatchNameLengthRule(max_length=86400), BudgetBatchCodeLengthRule(max_length=16), BudgetBatchRegionLengthRule(max_length=86400), BudgetBatchAllowedNameRule(allowed=["regional", "manual", "global"]), BudgetBatchRequiredCodeRule(message="budget batch needs this field")],
    )


class BudgetBatchStore(Protocol):
    """Keeps budget batches by code."""

    def find(self, code: str) -> BudgetBatch | None: ...

    def save(self, item: BudgetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetBatch]: ...


@dataclass
class MemoryBudgetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetBatch]
    order: list[str]

    def find(self, code: str) -> BudgetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetBatch) -> None:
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

    def list(self) -> list[BudgetBatch]:
        out: list[BudgetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_batch_store() -> BudgetBatchStore:
    return MemoryBudgetBatchStore(items={}, order=[])


@dataclass
class CachedBudgetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetBatchStore
    entries: dict[str, BudgetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetBatch]:
        return self.inner.list()


def new_cached_budget_batch_store(inner: MemoryBudgetBatchStore, ttl: int, clock: Clock) -> BudgetBatchStore:
    return CachedBudgetBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetBatchQuery:
    """Selects budget batches. Empty fields match all."""

    region: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetBatch]) -> list[BudgetBatch]:
        matched: list[BudgetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_batches(store: BudgetBatchStore, query: BudgetBatchQuery) -> list[BudgetBatch]:
    return query.apply(store.list())


class BudgetBatchAdjuster(Protocol):
    """One step of the budget batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetBatch, value: float) -> float: ...


@dataclass
class PercentBudgetBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBudgetBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionBudgetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BudgetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetBatchEngine:
    """Runs the budget batch steps in order and keeps a trace of each."""

    steps: list[BudgetBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BudgetBatch) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_budget_batch_engine() -> BudgetBatchEngine:
    return BudgetBatchEngine(
        steps=[PercentBudgetBatchAdjuster(percent=16.3), TieredBudgetBatchAdjuster(bounds=[2558.0, 4367.0, 6434.0, 8428.0], rates=[1.09, 0.95, 0.85, 1.08]), RegionBudgetBatchAdjuster(factors={"retail": 1.25})],
        trace=[],
        floor=0.7,
        ceiling=7005.8,
    )


def normalize_budget_batch_code(code: str) -> str:
    """Puts a budget batch code in its canonical BB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BB-"):
        return clean
    return f"BB-{clean.replace(' ', '-')}"


def budget_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_budget_batch(score: float) -> str:
    """Names the band a budget batch score falls in."""
    if score < 15.9:
        return "elevated"
    if score < 69.4:
        return "high"
    if score < 69.7:
        return "ok"
    return "watch"


def budget_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
