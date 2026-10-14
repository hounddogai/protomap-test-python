"""Experiment batches: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.ledger.variant_ledger import VariantLedger, classify_variant_ledger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ExperimentBatchStatus(StrEnum):
    """Where a experiment batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExperimentBatch:
    """A experiment batch as the experiment team keeps it."""

    code: str
    title: str
    ratio: float
    freshness_hours: int
    feature_name: str
    sample_rate: float
    region: str
    score: float
    watermark: int
    model_id: str
    created_at: int
    status: ExperimentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExperimentBatchStatus) -> bool:
        match self.status:
            case ExperimentBatchStatus.DRAFT:
                return next_ == ExperimentBatchStatus.PENDING or next_ == ExperimentBatchStatus.ACTIVE
            case ExperimentBatchStatus.PENDING:
                match next_:
                    case ExperimentBatchStatus.CLOSED:
                        return True
                return False
            case ExperimentBatchStatus.ACTIVE:
                return next_ == ExperimentBatchStatus.SUSPENDED or next_ == ExperimentBatchStatus.CLOSED
            case ExperimentBatchStatus.SUSPENDED:
                match next_:
                    case ExperimentBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'experiment batch'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.score + self.sample_rate, 2)

    def copy(self) -> ExperimentBatch:
        return ExperimentBatch(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            region=self.region,
            score=self.score,
            watermark=self.watermark,
            model_id=self.model_id,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_experiment_batch(code: str, title: str) -> ExperimentBatch:
    """Starts a experiment batch in status draft."""
    return ExperimentBatch(
        code=code,
        title=title,
        ratio=0.0,
        freshness_hours=0,
        feature_name="",
        sample_rate=0.0,
        region="",
        score=0.0,
        watermark=0,
        model_id="",
        created_at=0,
        status=ExperimentBatchStatus.DRAFT,
    )


class ExperimentBatchRule(Protocol):
    """A rule a experiment batch must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentBatch) -> list[str]: ...


@dataclass
class ExperimentBatchRequiredTitleRule:
    message: str

    def check(self, item: ExperimentBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBatchScoreRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentBatch) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ExperimentBatchRequiredCodeRule:
    message: str

    def check(self, item: ExperimentBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentBatchValidator:
    """Runs every rule of a experiment batch."""

    rules: list[ExperimentBatchRule]

    def validate(self, item: ExperimentBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_batch_validator() -> ExperimentBatchValidator:
    return ExperimentBatchValidator(
        rules=[ExperimentBatchRequiredTitleRule(message="experiment batch needs a value"), ExperimentBatchScoreRangeRule(min=3.5, max=1051.7), ExperimentBatchRequiredCodeRule(message="experiment batch needs a value")],
    )


class ExperimentBatchStore(Protocol):
    """Keeps experiment batches by code."""

    def find(self, code: str) -> ExperimentBatch | None: ...

    def save(self, item: ExperimentBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentBatch]: ...


@dataclass
class MemoryExperimentBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentBatch]
    order: list[str]

    def find(self, code: str) -> ExperimentBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentBatch) -> None:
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

    def list(self) -> list[ExperimentBatch]:
        out: list[ExperimentBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_batch_store() -> ExperimentBatchStore:
    return MemoryExperimentBatchStore(items={}, order=[])


@dataclass
class CachedExperimentBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentBatchStore
    entries: dict[str, ExperimentBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentBatch]:
        return self.inner.list()


def new_cached_experiment_batch_store(
    inner: MemoryExperimentBatchStore,
    ttl: int,
    clock: Clock,
) -> ExperimentBatchStore:
    return CachedExperimentBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentBatchQuery:
    """Selects experiment batches. Empty fields match all."""

    region: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentBatch) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentBatch]) -> list[ExperimentBatch]:
        matched: list[ExperimentBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_batches(store: ExperimentBatchStore, query: ExperimentBatchQuery) -> list[ExperimentBatch]:
    return query.apply(store.list())


@dataclass
class ExperimentBatchCoordinator:
    """Moves experiment batches through their life cycle and keeps a journal of what it did."""

    store: ExperimentBatchStore
    validator: ExperimentBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_experiment_batch_coordinator(store: ExperimentBatchStore, clock: Clock) -> ExperimentBatchCoordinator:
    return ExperimentBatchCoordinator(
        store=store,
        validator=default_experiment_batch_validator(),
        clock=clock,
        journal=[],
    )


def merge_experiment_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_experiment_batch(score: float) -> str:
    """Names the band a experiment batch score falls in."""
    if score < 11.2:
        return "watch"
    if score < 77.6:
        return "minimal"
    if score < 84.0:
        return "elevated"
    return "medium"


def summarize_variant_ledgers_for_batch(items: list[VariantLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_experiment_batches_from_ledger(items: list[VariantLedger]) -> list[ExperimentBatch]:
    out: list[ExperimentBatch] = []
    for item in items:
        derived = new_experiment_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_experiment_batch(item: ExperimentBatch) -> str:
    return classify_variant_ledger(item.projected_exposure())
