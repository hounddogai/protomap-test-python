"""Adaptive profile batches: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveProfileBatchStatus(StrEnum):
    """Where a adaptive profile batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveProfileBatch:
    """The record of a adaptive profile batch and its current status."""

    code: str
    title: str
    limit: int
    version: int
    grace_days: int
    partition: str
    schema_version: int
    visible: bool
    window_days: int
    cost: float
    status: AdaptiveProfileBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileBatchStatus) -> bool:
        match self.status:
            case AdaptiveProfileBatchStatus.OPEN:
                return next_ == AdaptiveProfileBatchStatus.RESOLVED or next_ == AdaptiveProfileBatchStatus.REOPENED
            case AdaptiveProfileBatchStatus.IN_REVIEW:
                return next_ == AdaptiveProfileBatchStatus.REOPENED or next_ == AdaptiveProfileBatchStatus.ARCHIVED
            case AdaptiveProfileBatchStatus.RESOLVED:
                return next_ == AdaptiveProfileBatchStatus.REOPENED or next_ == AdaptiveProfileBatchStatus.ARCHIVED
            case AdaptiveProfileBatchStatus.REOPENED:
                return next_ == AdaptiveProfileBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveProfileBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) + float(self.schema_version), 2)

    def copy(self) -> AdaptiveProfileBatch:
        return AdaptiveProfileBatch(
            code=self.code,
            title=self.title,
            limit=self.limit,
            version=self.version,
            grace_days=self.grace_days,
            partition=self.partition,
            schema_version=self.schema_version,
            visible=self.visible,
            window_days=self.window_days,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_profile_batch(code: str, title: str) -> AdaptiveProfileBatch:
    """Starts a adaptive profile batch in status open."""
    return AdaptiveProfileBatch(
        code=code,
        title=title,
        limit=0,
        version=0,
        grace_days=0,
        partition="",
        schema_version=0,
        visible=False,
        window_days=0,
        cost=0.0,
        status=AdaptiveProfileBatchStatus.OPEN,
    )


class AdaptiveProfileBatchRule(Protocol):
    """A rule a adaptive profile batch must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileBatch) -> list[str]: ...


@dataclass
class AdaptiveProfileBatchVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveProfileBatch) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveProfileBatchTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfileBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfileBatchLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveProfileBatch) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveProfileBatchValidator:
    """Runs every rule of a adaptive profile batch."""

    rules: list[AdaptiveProfileBatchRule]

    def validate(self, item: AdaptiveProfileBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfileBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_batch_validator() -> AdaptiveProfileBatchValidator:
    return AdaptiveProfileBatchValidator(
        rules=[AdaptiveProfileBatchVersionRangeRule(min=64, max=3600), AdaptiveProfileBatchTitleLengthRule(max_length=32), AdaptiveProfileBatchLimitRangeRule(min=32, max=120)],
    )


class AdaptiveProfileBatchStore(Protocol):
    """Keeps adaptive profile batches by code."""

    def find(self, code: str) -> AdaptiveProfileBatch | None: ...

    def save(self, item: AdaptiveProfileBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveProfileBatch]: ...


@dataclass
class MemoryAdaptiveProfileBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveProfileBatch]
    order: list[str]

    def find(self, code: str) -> AdaptiveProfileBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveProfileBatch) -> None:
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

    def list(self) -> list[AdaptiveProfileBatch]:
        out: list[AdaptiveProfileBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_profile_batch_store() -> AdaptiveProfileBatchStore:
    return MemoryAdaptiveProfileBatchStore(items={}, order=[])


@dataclass
class CachedAdaptiveProfileBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveProfileBatchStore
    entries: dict[str, AdaptiveProfileBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveProfileBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveProfileBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveProfileBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveProfileBatch]:
        return self.inner.list()


def new_cached_adaptive_profile_batch_store(
    inner: MemoryAdaptiveProfileBatchStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveProfileBatchStore:
    return CachedAdaptiveProfileBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveProfileBatchQuery:
    """Selects adaptive profile batches. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveProfileBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveProfileBatch]) -> list[AdaptiveProfileBatch]:
        matched: list[AdaptiveProfileBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_profile_batches(
    store: AdaptiveProfileBatchStore,
    query: AdaptiveProfileBatchQuery,
) -> list[AdaptiveProfileBatch]:
    return query.apply(store.list())


class AdaptiveProfileBatchAdjuster(Protocol):
    """One step of the adaptive profile batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveProfileBatch, value: float) -> float: ...


@dataclass
class MinimumAdaptiveProfileBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveProfileBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveProfileBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveProfileBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveProfileBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveProfileBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveProfileBatchEngine:
    """Runs the adaptive profile batch steps in order and keeps a trace of each."""

    steps: list[AdaptiveProfileBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveProfileBatch) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AdaptiveProfileBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_profile_batch_engine() -> AdaptiveProfileBatchEngine:
    return AdaptiveProfileBatchEngine(
        steps=[MinimumAdaptiveProfileBatchAdjuster(minimum=39.2), TieredAdaptiveProfileBatchAdjuster(bounds=[190.0, 3559.0, 5483.0, 8871.0], rates=[1.14, 1.01, 0.88, 0.97]), CapAdaptiveProfileBatchAdjuster(cap=2697.0)],
        trace=[],
        floor=4.6,
        ceiling=3489.9,
    )


@dataclass
class AdaptiveProfileBatchView:
    """How screens and exports show a adaptive profile batch."""

    code: str
    title: str
    limit: str
    version_text: str
    grace_days: str
    partition: str
    schema_version: str
    visible: str
    window_days: str
    cost: str
    status_label: str


def to_adaptive_profile_batch_view(item: AdaptiveProfileBatch) -> AdaptiveProfileBatchView:
    return AdaptiveProfileBatchView(
        code=item.code,
        title=item.title,
        limit=str(item.limit),
        version_text=str(item.version),
        grace_days=str(item.grace_days),
        partition=item.partition,
        schema_version=str(item.schema_version),
        visible=f"{item.visible}",
        window_days=str(item.window_days),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_profile_batch_views(items: list[AdaptiveProfileBatch]) -> list[AdaptiveProfileBatchView]:
    views: list[AdaptiveProfileBatchView] = []
    for item in items:
        views.append(to_adaptive_profile_batch_view(item))
    return views


def sum_adaptive_profile_batch_view(view: AdaptiveProfileBatchView) -> float:
    parsed_limit = int(view.limit)
    parsed_version = int(view.version_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_limit) + float(parsed_version) + float(parsed_grace_days)


@dataclass
class AdaptiveProfileBatchService:
    """Moves adaptive profile batches through their life cycle and keeps a journal of what it did."""

    store: AdaptiveProfileBatchStore
    validator: AdaptiveProfileBatchValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveProfileBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveProfileBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveProfileBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive profile batch {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_profile_batch_service(
    store: AdaptiveProfileBatchStore,
    clock: Clock,
) -> AdaptiveProfileBatchService:
    return AdaptiveProfileBatchService(
        store=store,
        validator=default_adaptive_profile_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_profile_batch_engine(),
    )


def merge_adaptive_profile_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_profile_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-profile-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_profile_batch(score: float) -> str:
    """Names the band a adaptive profile batch score falls in."""
    if score < 19.9:
        return "watch"
    if score < 26.5:
        return "ok"
    if score < 42.7:
        return "medium"
    return "critical"
