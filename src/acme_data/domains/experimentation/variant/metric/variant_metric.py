"""Variant metrics: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class VariantMetricStatus(StrEnum):
    """Where a variant metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantMetric:
    """One variant metric, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    score: float
    active: bool
    retries: int
    limit: int
    sequence: int
    status: VariantMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantMetricStatus) -> bool:
        match self.status:
            case VariantMetricStatus.REQUESTED:
                return next_ == VariantMetricStatus.GRANTED
            case VariantMetricStatus.GRANTED:
                return next_ == VariantMetricStatus.EXPIRED
            case VariantMetricStatus.REVOKED:
                return next_ == VariantMetricStatus.EXPIRED
        return False

    def move_to(self, next_: VariantMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.score - float(self.sequence), 2)

    def copy(self) -> VariantMetric:
        return VariantMetric(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            score=self.score,
            active=self.active,
            retries=self.retries,
            limit=self.limit,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_metric(code: str, title: str) -> VariantMetric:
    """Starts a variant metric in status requested."""
    return VariantMetric(
        code=code,
        title=title,
        reviewer="",
        score=0.0,
        active=False,
        retries=0,
        limit=0,
        sequence=0,
        status=VariantMetricStatus.REQUESTED,
    )


class VariantMetricRule(Protocol):
    """A rule a variant metric must pass. Check returns its problems, or none."""

    def check(self, item: VariantMetric) -> list[str]: ...


@dataclass
class VariantMetricCodePrefixRule:
    prefix: str

    def check(self, item: VariantMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantMetricRequiredReviewerRule:
    message: str

    def check(self, item: VariantMetric) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantMetricReviewerLengthRule:
    max_length: int

    def check(self, item: VariantMetric) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantMetricSequenceRangeRule:
    min: int
    max: int

    def check(self, item: VariantMetric) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantMetricValidator:
    """Runs every rule of a variant metric."""

    rules: list[VariantMetricRule]

    def validate(self, item: VariantMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_metric_validator() -> VariantMetricValidator:
    return VariantMetricValidator(
        rules=[VariantMetricCodePrefixRule(prefix="REF"), VariantMetricRequiredReviewerRule(message="variant metric needs a value"), VariantMetricReviewerLengthRule(max_length=86400), VariantMetricSequenceRangeRule(min=255, max=86400)],
    )


class VariantMetricStore(Protocol):
    """Keeps variant metrics by code."""

    def find(self, code: str) -> VariantMetric | None: ...

    def save(self, item: VariantMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantMetric]: ...


@dataclass
class MemoryVariantMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantMetric]
    order: list[str]

    def find(self, code: str) -> VariantMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantMetric) -> None:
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

    def list(self) -> list[VariantMetric]:
        out: list[VariantMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_metric_store() -> VariantMetricStore:
    return MemoryVariantMetricStore(items={}, order=[])


@dataclass
class CachedVariantMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantMetricStore
    entries: dict[str, VariantMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantMetric]:
        return self.inner.list()


def new_cached_variant_metric_store(inner: MemoryVariantMetricStore, ttl: int, clock: Clock) -> VariantMetricStore:
    return CachedVariantMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantMetricQuery:
    """Selects variant metrics. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantMetric]) -> list[VariantMetric]:
        matched: list[VariantMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_metrics(store: VariantMetricStore, query: VariantMetricQuery) -> list[VariantMetric]:
    return query.apply(store.list())


class VariantMetricModifier(Protocol):
    """One step of the variant metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantMetric, value: float) -> float: ...


@dataclass
class RoundingVariantMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedVariantMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantMetricRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: VariantMetric, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumVariantMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredVariantMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapVariantMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class VariantMetricEngine:
    """Runs the variant metric steps in order and keeps a trace of each."""

    steps: list[VariantMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantMetric) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[VariantMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_metric_engine(flags: Registry) -> VariantMetricEngine:
    return VariantMetricEngine(
        steps=[RoundingVariantMetricAdjuster(step=0.25), FlaggedVariantMetricAdjuster(flags=flags, flag="variant-metric-legacy", percent=-4.8), VariantMetricRetriesOffsetAdjuster(weight=1.27), MinimumVariantMetricAdjuster(minimum=29.1), TieredVariantMetricAdjuster(bounds=[3550.0, 5755.0], rates=[0.9, 0.85]), CapVariantMetricAdjuster(cap=33714.0)],
        trace=[],
        floor=1.2,
        ceiling=11288.0,
    )


def variant_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35195.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35195.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_variant_metric_code(code: str) -> str:
    """Puts a variant metric code in its canonical VM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VM-"):
        return clean
    return f"VM-{clean.replace(' ', '-')}"


def variant_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
