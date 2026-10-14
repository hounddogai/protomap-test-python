"""Adaptive glossary term metrics: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveGlossaryTermMetricStatus(StrEnum):
    """Where a adaptive glossary term metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveGlossaryTermMetric:
    """A adaptive glossary term metric. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    approved: bool
    tags: list[str]
    quantity: int
    batch_size: int
    external_ref: str
    status: AdaptiveGlossaryTermMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveGlossaryTermMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveGlossaryTermMetricStatus) -> bool:
        match self.status:
            case AdaptiveGlossaryTermMetricStatus.CREATED:
                match next_:
                    case AdaptiveGlossaryTermMetricStatus.VALIDATED | AdaptiveGlossaryTermMetricStatus.RETIRED:
                        return True
                return False
            case AdaptiveGlossaryTermMetricStatus.VALIDATED:
                return next_ == AdaptiveGlossaryTermMetricStatus.RETIRED
            case AdaptiveGlossaryTermMetricStatus.PUBLISHED:
                match next_:
                    case AdaptiveGlossaryTermMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveGlossaryTermMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive glossary term metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.quantity) + float(self.batch_size), 2)

    def copy(self) -> AdaptiveGlossaryTermMetric:
        return AdaptiveGlossaryTermMetric(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            approved=self.approved,
            tags=self.tags,
            quantity=self.quantity,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_glossary_term_metric(code: str, name: str) -> AdaptiveGlossaryTermMetric:
    """Starts a adaptive glossary term metric in status created."""
    return AdaptiveGlossaryTermMetric(
        code=code,
        name=name,
        model_id="",
        approved=False,
        tags=[],
        quantity=0,
        batch_size=0,
        external_ref="",
        status=AdaptiveGlossaryTermMetricStatus.CREATED,
    )


class AdaptiveGlossaryTermMetricStore(Protocol):
    """Keeps adaptive glossary term metrics by code."""

    def find(self, code: str) -> AdaptiveGlossaryTermMetric | None: ...

    def save(self, item: AdaptiveGlossaryTermMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveGlossaryTermMetric]: ...


@dataclass
class MemoryAdaptiveGlossaryTermMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveGlossaryTermMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveGlossaryTermMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveGlossaryTermMetric) -> None:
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

    def list(self) -> list[AdaptiveGlossaryTermMetric]:
        out: list[AdaptiveGlossaryTermMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_glossary_term_metric_store() -> AdaptiveGlossaryTermMetricStore:
    return MemoryAdaptiveGlossaryTermMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveGlossaryTermMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveGlossaryTermMetricStore
    entries: dict[str, AdaptiveGlossaryTermMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveGlossaryTermMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveGlossaryTermMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveGlossaryTermMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveGlossaryTermMetric]:
        return self.inner.list()


def new_cached_adaptive_glossary_term_metric_store(
    inner: MemoryAdaptiveGlossaryTermMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveGlossaryTermMetricStore:
    return CachedAdaptiveGlossaryTermMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveGlossaryTermMetricQuery:
    """Selects adaptive glossary term metrics. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveGlossaryTermMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveGlossaryTermMetric]) -> list[AdaptiveGlossaryTermMetric]:
        matched: list[AdaptiveGlossaryTermMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_glossary_term_metrics(
    store: AdaptiveGlossaryTermMetricStore,
    query: AdaptiveGlossaryTermMetricQuery,
) -> list[AdaptiveGlossaryTermMetric]:
    return query.apply(store.list())


class AdaptiveGlossaryTermMetricModifier(Protocol):
    """One step of the adaptive glossary term metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float: ...


@dataclass
class TieredAdaptiveGlossaryTermMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveGlossaryTermMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameAdaptiveGlossaryTermMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveGlossaryTermMetricQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedAdaptiveGlossaryTermMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveGlossaryTermMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveGlossaryTermMetricEngine:
    """Runs the adaptive glossary term metric steps in order and keeps a trace of each."""

    steps: list[AdaptiveGlossaryTermMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveGlossaryTermMetric) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[AdaptiveGlossaryTermMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_glossary_term_metric_engine(flags: Registry) -> AdaptiveGlossaryTermMetricEngine:
    return AdaptiveGlossaryTermMetricEngine(
        steps=[TieredAdaptiveGlossaryTermMetricAdjuster(bounds=[2272.0, 5658.0, 7168.0], rates=[0.94, 1.11, 0.84]), CapAdaptiveGlossaryTermMetricAdjuster(cap=41735.0), NameAdaptiveGlossaryTermMetricAdjuster(factors={"retail": 0.94, "west": 1.12}), AdaptiveGlossaryTermMetricQuantityOffsetAdjuster(weight=1.29), FlaggedAdaptiveGlossaryTermMetricAdjuster(flags=flags, flag="adaptive-glossary-term-metric-capped", percent=-0.2)],
        trace=[],
        floor=3.0,
        ceiling=51403.7,
    )


def normalize_adaptive_glossary_term_metric_code(code: str) -> str:
    """Puts a adaptive glossary term metric code in its canonical AGTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AGTM-"):
        return clean
    return f"AGTM-{clean.replace(' ', '-')}"


def probe_adaptive_glossary_term_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-glossary-term-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_glossary_term_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
