"""Default cache entry thresholds: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultCacheEntryThresholdStatus(StrEnum):
    """Where a default cache entry threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultCacheEntryThreshold:
    """The record of a default cache entry threshold and its current status."""

    code: str
    title: str
    threshold: float
    segment: str
    updated_at: int
    tags: list[str]
    created_at: int
    currency: str
    active: bool
    status: DefaultCacheEntryThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryThresholdStatus) -> bool:
        match self.status:
            case DefaultCacheEntryThresholdStatus.CREATED:
                return next_ == DefaultCacheEntryThresholdStatus.PUBLISHED or next_ == DefaultCacheEntryThresholdStatus.RETIRED
            case DefaultCacheEntryThresholdStatus.VALIDATED:
                match next_:
                    case DefaultCacheEntryThresholdStatus.RETIRED:
                        return True
                return False
            case DefaultCacheEntryThresholdStatus.PUBLISHED:
                match next_:
                    case DefaultCacheEntryThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCacheEntryThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'default cache entry threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) + float(self.updated_at), 2)

    def copy(self) -> DefaultCacheEntryThreshold:
        return DefaultCacheEntryThreshold(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            segment=self.segment,
            updated_at=self.updated_at,
            tags=self.tags,
            created_at=self.created_at,
            currency=self.currency,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_cache_entry_threshold(code: str, title: str) -> DefaultCacheEntryThreshold:
    """Starts a default cache entry threshold in status created."""
    return DefaultCacheEntryThreshold(
        code=code,
        title=title,
        threshold=0.0,
        segment="",
        updated_at=0,
        tags=[],
        created_at=0,
        currency="",
        active=False,
        status=DefaultCacheEntryThresholdStatus.CREATED,
    )


class DefaultCacheEntryThresholdRule(Protocol):
    """A rule a default cache entry threshold must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCacheEntryThreshold) -> list[str]: ...


@dataclass
class DefaultCacheEntryThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCacheEntryThreshold) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class DefaultCacheEntryThresholdThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DefaultCacheEntryThreshold) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class DefaultCacheEntryThresholdActiveGuardRule:
    limit: float

    def check(self, item: DefaultCacheEntryThreshold) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class DefaultCacheEntryThresholdRequiredSegmentRule:
    message: str

    def check(self, item: DefaultCacheEntryThreshold) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCacheEntryThresholdValidator:
    """Runs every rule of a default cache entry threshold."""

    rules: list[DefaultCacheEntryThresholdRule]

    def validate(self, item: DefaultCacheEntryThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultCacheEntryThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCacheEntryThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cache_entry_threshold_validator() -> DefaultCacheEntryThresholdValidator:
    return DefaultCacheEntryThresholdValidator(
        rules=[DefaultCacheEntryThresholdUpdatedAtRangeRule(min=255, max=86400), DefaultCacheEntryThresholdThresholdRangeRule(min=9.4, max=3113.1), DefaultCacheEntryThresholdActiveGuardRule(limit=5.8), DefaultCacheEntryThresholdRequiredSegmentRule(message="default cache entry threshold needs an entry")],
    )


class DefaultCacheEntryThresholdStore(Protocol):
    """Keeps default cache entry thresholds by code."""

    def find(self, code: str) -> DefaultCacheEntryThreshold | None: ...

    def save(self, item: DefaultCacheEntryThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCacheEntryThreshold]: ...


@dataclass
class MemoryDefaultCacheEntryThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCacheEntryThreshold]
    order: list[str]

    def find(self, code: str) -> DefaultCacheEntryThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCacheEntryThreshold) -> None:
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

    def list(self) -> list[DefaultCacheEntryThreshold]:
        out: list[DefaultCacheEntryThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cache_entry_threshold_store() -> DefaultCacheEntryThresholdStore:
    return MemoryDefaultCacheEntryThresholdStore(items={}, order=[])


@dataclass
class CachedDefaultCacheEntryThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCacheEntryThresholdStore
    entries: dict[str, DefaultCacheEntryThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCacheEntryThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCacheEntryThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCacheEntryThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCacheEntryThreshold]:
        return self.inner.list()


def new_cached_default_cache_entry_threshold_store(
    inner: MemoryDefaultCacheEntryThresholdStore,
    ttl: int,
    clock: Clock,
) -> DefaultCacheEntryThresholdStore:
    return CachedDefaultCacheEntryThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCacheEntryThresholdQuery:
    """Selects default cache entry thresholds. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCacheEntryThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCacheEntryThreshold]) -> list[DefaultCacheEntryThreshold]:
        matched: list[DefaultCacheEntryThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cache_entry_thresholds(
    store: DefaultCacheEntryThresholdStore,
    query: DefaultCacheEntryThresholdQuery,
) -> list[DefaultCacheEntryThreshold]:
    return query.apply(store.list())


class DefaultCacheEntryThresholdFactor(Protocol):
    """One step of the default cache entry threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultCacheEntryThreshold, value: float) -> float: ...


@dataclass
class PercentDefaultCacheEntryThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultCacheEntryThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultCacheEntryThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultCacheEntryThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultCacheEntryThresholdUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: DefaultCacheEntryThreshold, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapDefaultCacheEntryThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultCacheEntryThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultCacheEntryThresholdEngine:
    """Runs the default cache entry threshold steps in order and keeps a trace of each."""

    steps: list[DefaultCacheEntryThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultCacheEntryThreshold) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultCacheEntryThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_cache_entry_threshold_engine() -> DefaultCacheEntryThresholdEngine:
    return DefaultCacheEntryThresholdEngine(
        steps=[PercentDefaultCacheEntryThresholdAdjuster(percent=13.4), TieredDefaultCacheEntryThresholdAdjuster(bounds=[395.0, 3833.0, 5033.0, 5957.0], rates=[1.13, 1.19, 1.08, 0.99]), DefaultCacheEntryThresholdUpdatedAtOffsetAdjuster(weight=0.27), CapDefaultCacheEntryThresholdAdjuster(cap=5325.0)],
        trace=[],
        floor=0.7,
        ceiling=27143.6,
    )


@dataclass
class DefaultCacheEntryThresholdView:
    """How screens and exports show a default cache entry threshold."""

    code: str
    title: str
    threshold: str
    segment: str
    updated_at: str
    created_at: str
    currency: str
    active: str
    status_label: str


def to_default_cache_entry_threshold_view(item: DefaultCacheEntryThreshold) -> DefaultCacheEntryThresholdView:
    return DefaultCacheEntryThresholdView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        segment=item.segment,
        updated_at=str(item.updated_at),
        created_at=str(item.created_at),
        currency=item.currency,
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_default_cache_entry_threshold_views(
    items: list[DefaultCacheEntryThreshold],
) -> list[DefaultCacheEntryThresholdView]:
    views: list[DefaultCacheEntryThresholdView] = []
    for item in items:
        views.append(to_default_cache_entry_threshold_view(item))
    return views


def sum_default_cache_entry_threshold_view(view: DefaultCacheEntryThresholdView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_updated_at = int(view.updated_at)
    parsed_created_at = int(view.created_at)
    return parsed_threshold + float(parsed_updated_at) + float(parsed_created_at)


@dataclass
class DefaultCacheEntryThresholdService:
    """Moves default cache entry thresholds through their life cycle and keeps a journal of what it did."""

    store: DefaultCacheEntryThresholdStore
    validator: DefaultCacheEntryThresholdValidator
    clock: Clock
    journal: list[str]
    engine: DefaultCacheEntryThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCacheEntryThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCacheEntryThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cache entry threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_cache_entry_threshold_service(
    store: DefaultCacheEntryThresholdStore,
    clock: Clock,
) -> DefaultCacheEntryThresholdService:
    return DefaultCacheEntryThresholdService(
        store=store,
        validator=default_default_cache_entry_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_default_cache_entry_threshold_engine(),
    )


def normalize_default_cache_entry_threshold_code(code: str) -> str:
    """Puts a default cache entry threshold code in its canonical DCET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCET-"):
        return clean
    return f"DCET-{clean.replace(' ', '-')}"


def merge_default_cache_entry_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_cache_entry_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
