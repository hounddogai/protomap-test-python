"""Seasonal guardrail batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalGuardrailBatchStatus(StrEnum):
    """Where a seasonal guardrail batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalGuardrailBatch:
    """The record of a seasonal guardrail batch and its current status."""

    code: str
    name: str
    accuracy: float
    freshness_hours: int
    region: str
    discount: float
    status: SeasonalGuardrailBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGuardrailBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGuardrailBatchStatus) -> bool:
        match self.status:
            case SeasonalGuardrailBatchStatus.REQUESTED:
                match next_:
                    case SeasonalGuardrailBatchStatus.EXPIRED:
                        return True
                return False
            case SeasonalGuardrailBatchStatus.GRANTED:
                match next_:
                    case SeasonalGuardrailBatchStatus.REVOKED | SeasonalGuardrailBatchStatus.EXPIRED:
                        return True
                return False
            case SeasonalGuardrailBatchStatus.REVOKED:
                match next_:
                    case SeasonalGuardrailBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalGuardrailBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal guardrail batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) * self.discount, 2)

    def copy(self) -> SeasonalGuardrailBatch:
        return SeasonalGuardrailBatch(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            region=self.region,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_guardrail_batch(code: str, name: str) -> SeasonalGuardrailBatch:
    """Starts a seasonal guardrail batch in status requested."""
    return SeasonalGuardrailBatch(
        code=code,
        name=name,
        accuracy=0.0,
        freshness_hours=0,
        region="",
        discount=0.0,
        status=SeasonalGuardrailBatchStatus.REQUESTED,
    )


class SeasonalGuardrailBatchRule(Protocol):
    """A rule a seasonal guardrail batch must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalGuardrailBatch) -> list[str]: ...


@dataclass
class SeasonalGuardrailBatchRequiredCodeRule:
    message: str

    def check(self, item: SeasonalGuardrailBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalGuardrailBatchCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalGuardrailBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalGuardrailBatchNameLengthRule:
    max_length: int

    def check(self, item: SeasonalGuardrailBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalGuardrailBatchValidator:
    """Runs every rule of a seasonal guardrail batch."""

    rules: list[SeasonalGuardrailBatchRule]

    def validate(self, item: SeasonalGuardrailBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalGuardrailBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalGuardrailBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_guardrail_batch_validator() -> SeasonalGuardrailBatchValidator:
    return SeasonalGuardrailBatchValidator(
        rules=[SeasonalGuardrailBatchRequiredCodeRule(message="seasonal guardrail batch needs an entry"), SeasonalGuardrailBatchCodePrefixRule(prefix="Q"), SeasonalGuardrailBatchNameLengthRule(max_length=80)],
    )


class SeasonalGuardrailBatchStore(Protocol):
    """Keeps seasonal guardrail batches by code."""

    def find(self, code: str) -> SeasonalGuardrailBatch | None: ...

    def save(self, item: SeasonalGuardrailBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalGuardrailBatch]: ...


@dataclass
class MemorySeasonalGuardrailBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalGuardrailBatch]
    order: list[str]

    def find(self, code: str) -> SeasonalGuardrailBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalGuardrailBatch) -> None:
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

    def list(self) -> list[SeasonalGuardrailBatch]:
        out: list[SeasonalGuardrailBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_guardrail_batch_store() -> SeasonalGuardrailBatchStore:
    return MemorySeasonalGuardrailBatchStore(items={}, order=[])


@dataclass
class CachedSeasonalGuardrailBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalGuardrailBatchStore
    entries: dict[str, SeasonalGuardrailBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalGuardrailBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalGuardrailBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalGuardrailBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalGuardrailBatch]:
        return self.inner.list()


def new_cached_seasonal_guardrail_batch_store(
    inner: MemorySeasonalGuardrailBatchStore,
    ttl: int,
    clock: Clock,
) -> SeasonalGuardrailBatchStore:
    return CachedSeasonalGuardrailBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalGuardrailBatchQuery:
    """Selects seasonal guardrail batches. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalGuardrailBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalGuardrailBatch]) -> list[SeasonalGuardrailBatch]:
        matched: list[SeasonalGuardrailBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_guardrail_batches(
    store: SeasonalGuardrailBatchStore,
    query: SeasonalGuardrailBatchQuery,
) -> list[SeasonalGuardrailBatch]:
    return query.apply(store.list())


class SeasonalGuardrailBatchModifier(Protocol):
    """One step of the seasonal guardrail batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float: ...


@dataclass
class CapSeasonalGuardrailBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalGuardrailBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionSeasonalGuardrailBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalGuardrailBatchAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class MinimumSeasonalGuardrailBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalGuardrailBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalGuardrailBatchEngine:
    """Runs the seasonal guardrail batch steps in order and keeps a trace of each."""

    steps: list[SeasonalGuardrailBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalGuardrailBatch) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalGuardrailBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_guardrail_batch_engine() -> SeasonalGuardrailBatchEngine:
    return SeasonalGuardrailBatchEngine(
        steps=[CapSeasonalGuardrailBatchAdjuster(cap=13647.0), TieredSeasonalGuardrailBatchAdjuster(bounds=[488.0, 9133.0, 9496.0, 9755.0], rates=[1.19, 1.13, 1.09, 0.91]), RegionSeasonalGuardrailBatchAdjuster(factors={"retail": 0.72, "east": 0.88}), SeasonalGuardrailBatchAccuracyOffsetAdjuster(weight=1.78), MinimumSeasonalGuardrailBatchAdjuster(minimum=31.2)],
        trace=[],
        floor=3.0,
        ceiling=16042.8,
    )


@dataclass
class SeasonalGuardrailBatchReport:
    """Totals of seasonal guardrail batches by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_seasonal_guardrail_batch_report(
    title: str,
    items: list[SeasonalGuardrailBatch],
    clock: Clock,
) -> SeasonalGuardrailBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalGuardrailBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalGuardrailBatchService:
    """Moves seasonal guardrail batches through their life cycle and keeps a journal of what it did."""

    store: SeasonalGuardrailBatchStore
    validator: SeasonalGuardrailBatchValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalGuardrailBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal guardrail batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalGuardrailBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal guardrail batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalGuardrailBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal guardrail batch {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_guardrail_batch_service(
    store: SeasonalGuardrailBatchStore,
    clock: Clock,
) -> SeasonalGuardrailBatchService:
    return SeasonalGuardrailBatchService(
        store=store,
        validator=default_seasonal_guardrail_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_guardrail_batch_engine(),
    )


def classify_seasonal_guardrail_batch(score: float) -> str:
    """Names the band a seasonal guardrail batch score falls in."""
    if score < 32.5:
        return "critical"
    if score < 57.9:
        return "medium"
    return "low"


def seasonal_guardrail_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78050.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78050.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_guardrail_batch_code(code: str) -> str:
    """Puts a seasonal guardrail batch code in its canonical SGB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SGB-"):
        return clean
    return f"SGB-{clean.replace(' ', '-')}"
