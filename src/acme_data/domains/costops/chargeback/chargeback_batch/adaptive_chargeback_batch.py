"""Adaptive chargeback batches: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveChargebackBatchStatus(StrEnum):
    """Where a adaptive chargeback batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveChargebackBatch:
    """The record of a adaptive chargeback batch and its current status."""

    code: str
    title: str
    external_ref: str
    grace_days: int
    visible: bool
    attempts: int
    batch_size: int
    status: AdaptiveChargebackBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackBatchStatus) -> bool:
        match self.status:
            case AdaptiveChargebackBatchStatus.REQUESTED:
                match next_:
                    case AdaptiveChargebackBatchStatus.EXPIRED:
                        return True
                return False
            case AdaptiveChargebackBatchStatus.GRANTED:
                return next_ == AdaptiveChargebackBatchStatus.REVOKED
            case AdaptiveChargebackBatchStatus.REVOKED:
                return next_ == AdaptiveChargebackBatchStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveChargebackBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive chargeback batch'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.grace_days) + float(self.batch_size), 2)

    def copy(self) -> AdaptiveChargebackBatch:
        return AdaptiveChargebackBatch(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            visible=self.visible,
            attempts=self.attempts,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_chargeback_batch(code: str, title: str) -> AdaptiveChargebackBatch:
    """Starts a adaptive chargeback batch in status requested."""
    return AdaptiveChargebackBatch(
        code=code,
        title=title,
        external_ref="",
        grace_days=0,
        visible=False,
        attempts=0,
        batch_size=0,
        status=AdaptiveChargebackBatchStatus.REQUESTED,
    )


class AdaptiveChargebackBatchRule(Protocol):
    """A rule a adaptive chargeback batch must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveChargebackBatch) -> list[str]: ...


@dataclass
class AdaptiveChargebackBatchGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveChargebackBatch) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveChargebackBatchExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveChargebackBatch) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveChargebackBatchRequiredExternalRefRule:
    message: str

    def check(self, item: AdaptiveChargebackBatch) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackBatchRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveChargebackBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackBatchBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveChargebackBatch) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveChargebackBatchValidator:
    """Runs every rule of a adaptive chargeback batch."""

    rules: list[AdaptiveChargebackBatchRule]

    def validate(self, item: AdaptiveChargebackBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveChargebackBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveChargebackBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_chargeback_batch_validator() -> AdaptiveChargebackBatchValidator:
    return AdaptiveChargebackBatchValidator(
        rules=[AdaptiveChargebackBatchGraceDaysRangeRule(min=64, max=64), AdaptiveChargebackBatchExternalRefLengthRule(max_length=255), AdaptiveChargebackBatchRequiredExternalRefRule(message="adaptive chargeback batch needs this field"), AdaptiveChargebackBatchRequiredTitleRule(message="adaptive chargeback batch needs a value"), AdaptiveChargebackBatchBatchSizeRangeRule(min=120, max=255)],
    )


class AdaptiveChargebackBatchStore(Protocol):
    """Keeps adaptive chargeback batches by code."""

    def find(self, code: str) -> AdaptiveChargebackBatch | None: ...

    def save(self, item: AdaptiveChargebackBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveChargebackBatch]: ...


@dataclass
class MemoryAdaptiveChargebackBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveChargebackBatch]
    order: list[str]

    def find(self, code: str) -> AdaptiveChargebackBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveChargebackBatch) -> None:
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

    def list(self) -> list[AdaptiveChargebackBatch]:
        out: list[AdaptiveChargebackBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_chargeback_batch_store() -> AdaptiveChargebackBatchStore:
    return MemoryAdaptiveChargebackBatchStore(items={}, order=[])


@dataclass
class CachedAdaptiveChargebackBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveChargebackBatchStore
    entries: dict[str, AdaptiveChargebackBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveChargebackBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveChargebackBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveChargebackBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveChargebackBatch]:
        return self.inner.list()


def new_cached_adaptive_chargeback_batch_store(
    inner: MemoryAdaptiveChargebackBatchStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveChargebackBatchStore:
    return CachedAdaptiveChargebackBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveChargebackBatchQuery:
    """Selects adaptive chargeback batches. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveChargebackBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveChargebackBatch]) -> list[AdaptiveChargebackBatch]:
        matched: list[AdaptiveChargebackBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_chargeback_batches(
    store: AdaptiveChargebackBatchStore,
    query: AdaptiveChargebackBatchQuery,
) -> list[AdaptiveChargebackBatch]:
    return query.apply(store.list())


class AdaptiveChargebackBatchModifier(Protocol):
    """One step of the adaptive chargeback batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveChargebackBatch, value: float) -> float: ...


@dataclass
class CapAdaptiveChargebackBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveChargebackBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveChargebackBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveChargebackBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveChargebackBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveChargebackBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveChargebackBatchEngine:
    """Runs the adaptive chargeback batch steps in order and keeps a trace of each."""

    steps: list[AdaptiveChargebackBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveChargebackBatch) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[AdaptiveChargebackBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_chargeback_batch_engine(flags: Registry) -> AdaptiveChargebackBatchEngine:
    return AdaptiveChargebackBatchEngine(
        steps=[CapAdaptiveChargebackBatchAdjuster(cap=20668.0), FlaggedAdaptiveChargebackBatchAdjuster(flags=flags, flag="adaptive-chargeback-batch-adaptive", percent=5.3), TieredAdaptiveChargebackBatchAdjuster(bounds=[3402.0, 7348.0], rates=[0.81, 0.89])],
        trace=[],
        floor=0.3,
        ceiling=61306.2,
    )


@dataclass
class AdaptiveChargebackBatchReport:
    """Totals of adaptive chargeback batches by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_adaptive_chargeback_batch_report(
    title: str,
    items: list[AdaptiveChargebackBatch],
    clock: Clock,
) -> AdaptiveChargebackBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveChargebackBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_chargeback_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_adaptive_chargeback_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-chargeback-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_chargeback_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 273.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 273.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_chargeback_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
