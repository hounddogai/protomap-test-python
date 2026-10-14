"""Pending glossary term batches: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.steward_adjustment.strict_steward_estimate import (
    StrictStewardEstimate,
    classify_strict_steward_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingGlossaryTermBatchStatus(StrEnum):
    """Where a pending glossary term batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingGlossaryTermBatch:
    """One pending glossary term batch, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    model_id: str
    sequence: int
    limit: int
    ratio: float
    status: PendingGlossaryTermBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGlossaryTermBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingGlossaryTermBatchStatus) -> bool:
        match self.status:
            case PendingGlossaryTermBatchStatus.DRAFT:
                match next_:
                    case PendingGlossaryTermBatchStatus.CLOSED:
                        return True
                return False
            case PendingGlossaryTermBatchStatus.PENDING:
                return next_ == PendingGlossaryTermBatchStatus.CLOSED
            case PendingGlossaryTermBatchStatus.ACTIVE:
                return next_ == PendingGlossaryTermBatchStatus.SUSPENDED or next_ == PendingGlossaryTermBatchStatus.CLOSED
            case PendingGlossaryTermBatchStatus.SUSPENDED:
                match next_:
                    case PendingGlossaryTermBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGlossaryTermBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending glossary term batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.ratio * float(self.limit), 2)

    def copy(self) -> PendingGlossaryTermBatch:
        return PendingGlossaryTermBatch(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            model_id=self.model_id,
            sequence=self.sequence,
            limit=self.limit,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_glossary_term_batch(code: str, title: str) -> PendingGlossaryTermBatch:
    """Starts a pending glossary term batch in status draft."""
    return PendingGlossaryTermBatch(
        code=code,
        title=title,
        floor_value=0.0,
        model_id="",
        sequence=0,
        limit=0,
        ratio=0.0,
        status=PendingGlossaryTermBatchStatus.DRAFT,
    )


class PendingGlossaryTermBatchRule(Protocol):
    """A rule a pending glossary term batch must pass. Check returns its problems, or none."""

    def check(self, item: PendingGlossaryTermBatch) -> list[str]: ...


@dataclass
class PendingGlossaryTermBatchSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PendingGlossaryTermBatch) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingGlossaryTermBatchRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingGlossaryTermBatch) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingGlossaryTermBatchTitleLengthRule:
    max_length: int

    def check(self, item: PendingGlossaryTermBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGlossaryTermBatchCodeLengthRule:
    max_length: int

    def check(self, item: PendingGlossaryTermBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGlossaryTermBatchRequiredModelIdRule:
    message: str

    def check(self, item: PendingGlossaryTermBatch) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingGlossaryTermBatchValidator:
    """Runs every rule of a pending glossary term batch."""

    rules: list[PendingGlossaryTermBatchRule]

    def validate(self, item: PendingGlossaryTermBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingGlossaryTermBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGlossaryTermBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_glossary_term_batch_validator() -> PendingGlossaryTermBatchValidator:
    return PendingGlossaryTermBatchValidator(
        rules=[PendingGlossaryTermBatchSequenceRangeRule(min=64, max=1000), PendingGlossaryTermBatchRatioRangeRule(min=7.8, max=540.6), PendingGlossaryTermBatchTitleLengthRule(max_length=16), PendingGlossaryTermBatchCodeLengthRule(max_length=3600), PendingGlossaryTermBatchRequiredModelIdRule(message="pending glossary term batch needs an entry")],
    )


class PendingGlossaryTermBatchStore(Protocol):
    """Keeps pending glossary term batches by code."""

    def find(self, code: str) -> PendingGlossaryTermBatch | None: ...

    def save(self, item: PendingGlossaryTermBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGlossaryTermBatch]: ...


@dataclass
class MemoryPendingGlossaryTermBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGlossaryTermBatch]
    order: list[str]

    def find(self, code: str) -> PendingGlossaryTermBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGlossaryTermBatch) -> None:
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

    def list(self) -> list[PendingGlossaryTermBatch]:
        out: list[PendingGlossaryTermBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_glossary_term_batch_store() -> PendingGlossaryTermBatchStore:
    return MemoryPendingGlossaryTermBatchStore(items={}, order=[])


@dataclass
class CachedPendingGlossaryTermBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGlossaryTermBatchStore
    entries: dict[str, PendingGlossaryTermBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGlossaryTermBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGlossaryTermBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGlossaryTermBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGlossaryTermBatch]:
        return self.inner.list()


def new_cached_pending_glossary_term_batch_store(
    inner: MemoryPendingGlossaryTermBatchStore,
    ttl: int,
    clock: Clock,
) -> PendingGlossaryTermBatchStore:
    return CachedPendingGlossaryTermBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGlossaryTermBatchQuery:
    """Selects pending glossary term batches. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGlossaryTermBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGlossaryTermBatch]) -> list[PendingGlossaryTermBatch]:
        matched: list[PendingGlossaryTermBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_glossary_term_batches(
    store: PendingGlossaryTermBatchStore,
    query: PendingGlossaryTermBatchQuery,
) -> list[PendingGlossaryTermBatch]:
    return query.apply(store.list())


class PendingGlossaryTermBatchFactor(Protocol):
    """One step of the pending glossary term batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float: ...


@dataclass
class RoundingPendingGlossaryTermBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingGlossaryTermBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitlePendingGlossaryTermBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingGlossaryTermBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPendingGlossaryTermBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingGlossaryTermBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingGlossaryTermBatchEngine:
    """Runs the pending glossary term batch steps in order and keeps a trace of each."""

    steps: list[PendingGlossaryTermBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingGlossaryTermBatch) -> float:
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

    def evaluate_all(self, items: list[PendingGlossaryTermBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_glossary_term_batch_engine(flags: Registry) -> PendingGlossaryTermBatchEngine:
    return PendingGlossaryTermBatchEngine(
        steps=[RoundingPendingGlossaryTermBatchAdjuster(step=1.0), TieredPendingGlossaryTermBatchAdjuster(bounds=[545.0, 1304.0, 6107.0, 7626.0], rates=[1.05, 1.04, 0.96, 0.85]), TitlePendingGlossaryTermBatchAdjuster(factors={"west": 0.73, "central": 1.31, "retail": 1.19}), FlaggedPendingGlossaryTermBatchAdjuster(flags=flags, flag="pending-glossary-term-batch-rolling", percent=9.7), PercentPendingGlossaryTermBatchAdjuster(percent=-18.1)],
        trace=[],
        floor=1.0,
        ceiling=92912.6,
    )


@dataclass
class PendingGlossaryTermBatchDesk:
    """Moves pending glossary term batches through their life cycle and keeps a journal of what it did."""

    store: PendingGlossaryTermBatchStore
    validator: PendingGlossaryTermBatchValidator
    clock: Clock
    journal: list[str]
    engine: PendingGlossaryTermBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingGlossaryTermBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingGlossaryTermBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term batch {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_pending_glossary_term_batch_desk(
    store: PendingGlossaryTermBatchStore,
    clock: Clock,
    flags: Registry,
) -> PendingGlossaryTermBatchDesk:
    return PendingGlossaryTermBatchDesk(
        store=store,
        validator=default_pending_glossary_term_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_glossary_term_batch_engine(flags),
    )


def pending_glossary_term_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_glossary_term_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_glossary_term_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19205.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19205.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_steward_estimates_for_batch(items: list[StrictStewardEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_pending_glossary_term_batches_from_estimate(
    items: list[StrictStewardEstimate],
) -> list[PendingGlossaryTermBatch]:
    out: list[PendingGlossaryTermBatch] = []
    for item in items:
        derived = new_pending_glossary_term_batch(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_pending_glossary_term_batch(item: PendingGlossaryTermBatch) -> str:
    return classify_strict_steward_estimate(item.weighted_load())
