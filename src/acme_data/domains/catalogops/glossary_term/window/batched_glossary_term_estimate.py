"""Batched glossary term estimates: the record, its validation rules, stores, calculation, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.mapping.classification_mapping import (
    normalize_classification_mapping_code,
)
from acme_data.domains.catalogops.classification.mapping.global_classification_policy import (
    GlobalClassificationPolicy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedGlossaryTermEstimateStatus(StrEnum):
    """Where a batched glossary term estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedGlossaryTermEstimate:
    """One batched glossary term estimate, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    sample_rate: float
    feature_name: str
    unit: str
    job_id: str
    score: float
    quantity: int
    timezone: str
    status: BatchedGlossaryTermEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGlossaryTermEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedGlossaryTermEstimateStatus) -> bool:
        match self.status:
            case BatchedGlossaryTermEstimateStatus.NEW:
                return next_ == BatchedGlossaryTermEstimateStatus.RUNNING or next_ == BatchedGlossaryTermEstimateStatus.FAILED
            case BatchedGlossaryTermEstimateStatus.QUEUED:
                match next_:
                    case BatchedGlossaryTermEstimateStatus.DONE:
                        return True
                return False
            case BatchedGlossaryTermEstimateStatus.RUNNING:
                return next_ == BatchedGlossaryTermEstimateStatus.DONE or next_ == BatchedGlossaryTermEstimateStatus.FAILED
            case BatchedGlossaryTermEstimateStatus.DONE:
                match next_:
                    case BatchedGlossaryTermEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedGlossaryTermEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched glossary term estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(self.sample_rate + float(self.quantity), 2)

    def copy(self) -> BatchedGlossaryTermEstimate:
        return BatchedGlossaryTermEstimate(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            unit=self.unit,
            job_id=self.job_id,
            score=self.score,
            quantity=self.quantity,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_glossary_term_estimate(code: str, name: str) -> BatchedGlossaryTermEstimate:
    """Starts a batched glossary term estimate in status new."""
    return BatchedGlossaryTermEstimate(
        code=code,
        name=name,
        freshness_hours=0,
        sample_rate=0.0,
        feature_name="",
        unit="",
        job_id="",
        score=0.0,
        quantity=0,
        timezone="",
        status=BatchedGlossaryTermEstimateStatus.NEW,
    )


class BatchedGlossaryTermEstimateRule(Protocol):
    """A rule a batched glossary term estimate must pass. Check returns its problems, or none."""

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]: ...


@dataclass
class BatchedGlossaryTermEstimateRequiredCodeRule:
    message: str

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermEstimateAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is too long"]
        return []


@dataclass
class BatchedGlossaryTermEstimateRequiredNameRule:
    message: str

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedGlossaryTermEstimateFeatureNameLengthRule:
    max_length: int

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedGlossaryTermEstimateCodeLengthRule:
    max_length: int

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedGlossaryTermEstimateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class BatchedGlossaryTermEstimateValidator:
    """Runs every rule of a batched glossary term estimate."""

    rules: list[BatchedGlossaryTermEstimateRule]

    def validate(self, item: BatchedGlossaryTermEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedGlossaryTermEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedGlossaryTermEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_glossary_term_estimate_validator() -> BatchedGlossaryTermEstimateValidator:
    return BatchedGlossaryTermEstimateValidator(
        rules=[BatchedGlossaryTermEstimateRequiredCodeRule(message="batched glossary term estimate needs an entry"), BatchedGlossaryTermEstimateAllowedFeatureNameRule(allowed=[]), BatchedGlossaryTermEstimateRequiredNameRule(message="batched glossary term estimate needs a value"), BatchedGlossaryTermEstimateFeatureNameLengthRule(max_length=86400), BatchedGlossaryTermEstimateCodeLengthRule(max_length=3600), BatchedGlossaryTermEstimateQuantityRangeRule(min=16, max=255)],
    )


class BatchedGlossaryTermEstimateStore(Protocol):
    """Keeps batched glossary term estimates by code."""

    def find(self, code: str) -> BatchedGlossaryTermEstimate | None: ...

    def save(self, item: BatchedGlossaryTermEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedGlossaryTermEstimate]: ...


@dataclass
class MemoryBatchedGlossaryTermEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedGlossaryTermEstimate]
    order: list[str]

    def find(self, code: str) -> BatchedGlossaryTermEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedGlossaryTermEstimate) -> None:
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

    def list(self) -> list[BatchedGlossaryTermEstimate]:
        out: list[BatchedGlossaryTermEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_glossary_term_estimate_store() -> BatchedGlossaryTermEstimateStore:
    return MemoryBatchedGlossaryTermEstimateStore(items={}, order=[])


@dataclass
class CachedBatchedGlossaryTermEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedGlossaryTermEstimateStore
    entries: dict[str, BatchedGlossaryTermEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedGlossaryTermEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedGlossaryTermEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedGlossaryTermEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedGlossaryTermEstimate]:
        return self.inner.list()


def new_cached_batched_glossary_term_estimate_store(
    inner: MemoryBatchedGlossaryTermEstimateStore,
    ttl: int,
    clock: Clock,
) -> BatchedGlossaryTermEstimateStore:
    return CachedBatchedGlossaryTermEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedGlossaryTermEstimateQuery:
    """Selects batched glossary term estimates. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedGlossaryTermEstimate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedGlossaryTermEstimate]) -> list[BatchedGlossaryTermEstimate]:
        matched: list[BatchedGlossaryTermEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_glossary_term_estimates(
    store: BatchedGlossaryTermEstimateStore,
    query: BatchedGlossaryTermEstimateQuery,
) -> list[BatchedGlossaryTermEstimate]:
    return query.apply(store.list())


class BatchedGlossaryTermEstimateModifier(Protocol):
    """One step of the batched glossary term estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float: ...


@dataclass
class FlaggedBatchedGlossaryTermEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedGlossaryTermEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedGlossaryTermEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedGlossaryTermEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitBatchedGlossaryTermEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedGlossaryTermEstimateFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: BatchedGlossaryTermEstimate, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class BatchedGlossaryTermEstimateEngine:
    """Runs the batched glossary term estimate steps in order and keeps a trace of each."""

    steps: list[BatchedGlossaryTermEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedGlossaryTermEstimate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedGlossaryTermEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_glossary_term_estimate_engine(flags: Registry) -> BatchedGlossaryTermEstimateEngine:
    return BatchedGlossaryTermEstimateEngine(
        steps=[FlaggedBatchedGlossaryTermEstimateAdjuster(flags=flags, flag="batched-glossary-term-estimate-fallback", percent=6.1), TieredBatchedGlossaryTermEstimateAdjuster(bounds=[657.0, 4014.0], rates=[0.95, 0.8]), MinimumBatchedGlossaryTermEstimateAdjuster(minimum=35.6), RoundingBatchedGlossaryTermEstimateAdjuster(step=0.05), UnitBatchedGlossaryTermEstimateAdjuster(factors={"south": 1.38, "online": 0.83, "retail": 1.35}), BatchedGlossaryTermEstimateFreshnessHoursOffsetAdjuster(weight=0.68)],
        trace=[],
        floor=0.9,
        ceiling=11272.2,
    )


def batched_glossary_term_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_glossary_term_estimate_code(code: str) -> str:
    """Puts a batched glossary term estimate code in its canonical BGTE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGTE-"):
        return clean
    return f"BGTE-{clean.replace(' ', '-')}"


def summarize_global_classification_policies_for_estimate(
    items: list[GlobalClassificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_glossary_term_estimates_from_policy(
    items: list[GlobalClassificationPolicy],
) -> list[BatchedGlossaryTermEstimate]:
    out: list[BatchedGlossaryTermEstimate] = []
    for item in items:
        derived = new_batched_glossary_term_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_batched_glossary_term_estimate(item: BatchedGlossaryTermEstimate) -> str:
    return normalize_classification_mapping_code(item.code)
