"""Batched domain bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedDomainBundleStatus(StrEnum):
    """Where a batched domain bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedDomainBundle:
    """The record of a batched domain bundle and its current status."""

    code: str
    name: str
    freshness_hours: int
    row_count: int
    segment: str
    country: str
    accuracy: float
    pinned: bool
    status: BatchedDomainBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDomainBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedDomainBundleStatus) -> bool:
        match self.status:
            case BatchedDomainBundleStatus.REQUESTED:
                return next_ == BatchedDomainBundleStatus.GRANTED
            case BatchedDomainBundleStatus.GRANTED:
                match next_:
                    case BatchedDomainBundleStatus.REVOKED:
                        return True
                return False
            case BatchedDomainBundleStatus.REVOKED:
                match next_:
                    case BatchedDomainBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDomainBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched domain bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched domain bundle'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) + self.accuracy, 2)

    def copy(self) -> BatchedDomainBundle:
        return BatchedDomainBundle(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            segment=self.segment,
            country=self.country,
            accuracy=self.accuracy,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_domain_bundle(code: str, name: str) -> BatchedDomainBundle:
    """Starts a batched domain bundle in status requested."""
    return BatchedDomainBundle(
        code=code,
        name=name,
        freshness_hours=0,
        row_count=0,
        segment="",
        country="",
        accuracy=0.0,
        pinned=False,
        status=BatchedDomainBundleStatus.REQUESTED,
    )


class BatchedDomainBundleRule(Protocol):
    """A rule a batched domain bundle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDomainBundle) -> list[str]: ...


@dataclass
class BatchedDomainBundleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: BatchedDomainBundle) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class BatchedDomainBundleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedDomainBundle) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BatchedDomainBundleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDomainBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDomainBundleRequiredCodeRule:
    message: str

    def check(self, item: BatchedDomainBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainBundleRequiredCountryRule:
    message: str

    def check(self, item: BatchedDomainBundle) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainBundleValidator:
    """Runs every rule of a batched domain bundle."""

    rules: list[BatchedDomainBundleRule]

    def validate(self, item: BatchedDomainBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDomainBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDomainBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_domain_bundle_validator() -> BatchedDomainBundleValidator:
    return BatchedDomainBundleValidator(
        rules=[BatchedDomainBundleFreshnessHoursRangeRule(min=3600, max=86400), BatchedDomainBundleRowCountRangeRule(min=120, max=86400), BatchedDomainBundleCodePrefixRule(prefix="OPS"), BatchedDomainBundleRequiredCodeRule(message="batched domain bundle needs an entry"), BatchedDomainBundleRequiredCountryRule(message="batched domain bundle needs this field")],
    )


class BatchedDomainBundleStore(Protocol):
    """Keeps batched domain bundles by code."""

    def find(self, code: str) -> BatchedDomainBundle | None: ...

    def save(self, item: BatchedDomainBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDomainBundle]: ...


@dataclass
class MemoryBatchedDomainBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDomainBundle]
    order: list[str]

    def find(self, code: str) -> BatchedDomainBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDomainBundle) -> None:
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

    def list(self) -> list[BatchedDomainBundle]:
        out: list[BatchedDomainBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_domain_bundle_store() -> BatchedDomainBundleStore:
    return MemoryBatchedDomainBundleStore(items={}, order=[])


@dataclass
class CachedBatchedDomainBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDomainBundleStore
    entries: dict[str, BatchedDomainBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDomainBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDomainBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDomainBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDomainBundle]:
        return self.inner.list()


def new_cached_batched_domain_bundle_store(
    inner: MemoryBatchedDomainBundleStore,
    ttl: int,
    clock: Clock,
) -> BatchedDomainBundleStore:
    return CachedBatchedDomainBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDomainBundleQuery:
    """Selects batched domain bundles. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDomainBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDomainBundle]) -> list[BatchedDomainBundle]:
        matched: list[BatchedDomainBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_domain_bundles(
    store: BatchedDomainBundleStore,
    query: BatchedDomainBundleQuery,
) -> list[BatchedDomainBundle]:
    return query.apply(store.list())


class BatchedDomainBundleStep(Protocol):
    """One step of the batched domain bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDomainBundle, value: float) -> float: ...


@dataclass
class PercentBatchedDomainBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDomainBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentBatchedDomainBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedDomainBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedDomainBundleAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: BatchedDomainBundle, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapBatchedDomainBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDomainBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedDomainBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDomainBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedDomainBundleEngine:
    """Runs the batched domain bundle steps in order and keeps a trace of each."""

    steps: list[BatchedDomainBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedDomainBundle) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedDomainBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_domain_bundle_engine() -> BatchedDomainBundleEngine:
    return BatchedDomainBundleEngine(
        steps=[PercentBatchedDomainBundleAdjuster(percent=14.8), SegmentBatchedDomainBundleAdjuster(factors={"west": 1.07, "retail": 0.9, "north": 0.86}), BatchedDomainBundleAccuracyOffsetAdjuster(weight=1.19), CapBatchedDomainBundleAdjuster(cap=1933.0), RoundingBatchedDomainBundleAdjuster(step=0.05)],
        trace=[],
        floor=2.8,
        ceiling=27870.2,
    )


@dataclass
class BatchedDomainBundleView:
    """How screens and exports show a batched domain bundle."""

    code: str
    name: str
    freshness_hours_text: str
    row_count_text: str
    segment: str
    country: str
    accuracy_text: str
    pinned: str
    status_label: str


def to_batched_domain_bundle_view(item: BatchedDomainBundle) -> BatchedDomainBundleView:
    return BatchedDomainBundleView(
        code=item.code,
        name=truncate(item.name, 40),
        freshness_hours_text=str(item.freshness_hours),
        row_count_text=str(item.row_count),
        segment=truncate(item.segment, 120),
        country=item.country,
        accuracy_text=format(item.accuracy, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_domain_bundle_views(items: list[BatchedDomainBundle]) -> list[BatchedDomainBundleView]:
    views: list[BatchedDomainBundleView] = []
    for item in items:
        views.append(to_batched_domain_bundle_view(item))
    return views


def sum_batched_domain_bundle_view(view: BatchedDomainBundleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_row_count = int(view.row_count_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_freshness_hours) + float(parsed_row_count) + parsed_accuracy


@dataclass
class BatchedDomainBundleCoordinator:
    """Moves batched domain bundles through their life cycle and keeps a journal of what it did."""

    store: BatchedDomainBundleStore
    validator: BatchedDomainBundleValidator
    clock: Clock
    journal: list[str]
    engine: BatchedDomainBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDomainBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDomainBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain bundle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_domain_bundle_coordinator(
    store: BatchedDomainBundleStore,
    clock: Clock,
) -> BatchedDomainBundleCoordinator:
    return BatchedDomainBundleCoordinator(
        store=store,
        validator=default_batched_domain_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_domain_bundle_engine(),
    )


def batched_domain_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_domain_bundle(score: float) -> str:
    """Names the band a batched domain bundle score falls in."""
    if score < 20.7:
        return "elevated"
    if score < 21.4:
        return "ok"
    return "minimal"


def merge_batched_domain_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
