"""Fallback backfill batches: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackBackfillBatchStatus(StrEnum):
    """Where a fallback backfill batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackBackfillBatch:
    """The record of a fallback backfill batch and its current status."""

    code: str
    title: str
    margin: float
    limit: int
    revision: int
    locale: str
    freshness_hours: int
    batch_size: int
    rate: float
    status: FallbackBackfillBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBackfillBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackBackfillBatchStatus) -> bool:
        match self.status:
            case FallbackBackfillBatchStatus.CREATED:
                match next_:
                    case FallbackBackfillBatchStatus.VALIDATED | FallbackBackfillBatchStatus.PUBLISHED:
                        return True
                return False
            case FallbackBackfillBatchStatus.VALIDATED:
                match next_:
                    case FallbackBackfillBatchStatus.PUBLISHED:
                        return True
                return False
            case FallbackBackfillBatchStatus.PUBLISHED:
                match next_:
                    case FallbackBackfillBatchStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBackfillBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback backfill batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) - float(self.limit), 2)

    def copy(self) -> FallbackBackfillBatch:
        return FallbackBackfillBatch(
            code=self.code,
            title=self.title,
            margin=self.margin,
            limit=self.limit,
            revision=self.revision,
            locale=self.locale,
            freshness_hours=self.freshness_hours,
            batch_size=self.batch_size,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_backfill_batch(code: str, title: str) -> FallbackBackfillBatch:
    """Starts a fallback backfill batch in status created."""
    return FallbackBackfillBatch(
        code=code,
        title=title,
        margin=0.0,
        limit=0,
        revision=0,
        locale="",
        freshness_hours=0,
        batch_size=0,
        rate=0.0,
        status=FallbackBackfillBatchStatus.CREATED,
    )


class FallbackBackfillBatchRule(Protocol):
    """A rule a fallback backfill batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBackfillBatch) -> list[str]: ...


@dataclass
class FallbackBackfillBatchRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillBatch) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class FallbackBackfillBatchLimitRangeRule:
    min: int
    max: int

    def check(self, item: FallbackBackfillBatch) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackBackfillBatchLocaleLengthRule:
    max_length: int

    def check(self, item: FallbackBackfillBatch) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackBackfillBatchMarginRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBackfillBatch) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class FallbackBackfillBatchValidator:
    """Runs every rule of a fallback backfill batch."""

    rules: list[FallbackBackfillBatchRule]

    def validate(self, item: FallbackBackfillBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackBackfillBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBackfillBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_backfill_batch_validator() -> FallbackBackfillBatchValidator:
    return FallbackBackfillBatchValidator(
        rules=[FallbackBackfillBatchRevisionRangeRule(min=120, max=86400), FallbackBackfillBatchLimitRangeRule(min=32, max=80), FallbackBackfillBatchLocaleLengthRule(max_length=86400), FallbackBackfillBatchMarginRangeRule(min=7.2, max=1857.9)],
    )


class FallbackBackfillBatchStore(Protocol):
    """Keeps fallback backfill batches by code."""

    def find(self, code: str) -> FallbackBackfillBatch | None: ...

    def save(self, item: FallbackBackfillBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackBackfillBatch]: ...


@dataclass
class MemoryFallbackBackfillBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackBackfillBatch]
    order: list[str]

    def find(self, code: str) -> FallbackBackfillBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackBackfillBatch) -> None:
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

    def list(self) -> list[FallbackBackfillBatch]:
        out: list[FallbackBackfillBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_backfill_batch_store() -> FallbackBackfillBatchStore:
    return MemoryFallbackBackfillBatchStore(items={}, order=[])


@dataclass
class CachedFallbackBackfillBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackBackfillBatchStore
    entries: dict[str, FallbackBackfillBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackBackfillBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackBackfillBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackBackfillBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackBackfillBatch]:
        return self.inner.list()


def new_cached_fallback_backfill_batch_store(
    inner: MemoryFallbackBackfillBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackBackfillBatchStore:
    return CachedFallbackBackfillBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackBackfillBatchQuery:
    """Selects fallback backfill batches. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackBackfillBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackBackfillBatch]) -> list[FallbackBackfillBatch]:
        matched: list[FallbackBackfillBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_backfill_batches(
    store: FallbackBackfillBatchStore,
    query: FallbackBackfillBatchQuery,
) -> list[FallbackBackfillBatch]:
    return query.apply(store.list())


class FallbackBackfillBatchModifier(Protocol):
    """One step of the fallback backfill batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float: ...


@dataclass
class RoundingFallbackBackfillBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackBackfillBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackBackfillBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackBackfillBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackBackfillBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackBackfillBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackBackfillBatchEngine:
    """Runs the fallback backfill batch steps in order and keeps a trace of each."""

    steps: list[FallbackBackfillBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackBackfillBatch) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[FallbackBackfillBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_backfill_batch_engine(flags: Registry) -> FallbackBackfillBatchEngine:
    return FallbackBackfillBatchEngine(
        steps=[RoundingFallbackBackfillBatchAdjuster(step=0.05), TieredFallbackBackfillBatchAdjuster(bounds=[130.0, 6410.0, 7246.0, 7732.0], rates=[1.02, 0.94, 1.07, 1.09]), MinimumFallbackBackfillBatchAdjuster(minimum=38.3), PercentFallbackBackfillBatchAdjuster(percent=13.7), FlaggedFallbackBackfillBatchAdjuster(flags=flags, flag="fallback-backfill-batch-seasonal", percent=1.6)],
        trace=[],
        floor=1.8,
        ceiling=86081.3,
    )


@dataclass
class FallbackBackfillBatchView:
    """How screens and exports show a fallback backfill batch."""

    code_text: str
    title: str
    margin: str
    limit_text: str
    revision_text: str
    locale: str
    freshness_hours: str
    batch_size: str
    rate: str
    status_label: str


def to_fallback_backfill_batch_view(item: FallbackBackfillBatch) -> FallbackBackfillBatchView:
    return FallbackBackfillBatchView(
        code_text=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        limit_text=str(item.limit),
        revision_text=str(item.revision),
        locale=item.locale,
        freshness_hours=str(item.freshness_hours),
        batch_size=str(item.batch_size),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_backfill_batch_views(items: list[FallbackBackfillBatch]) -> list[FallbackBackfillBatchView]:
    views: list[FallbackBackfillBatchView] = []
    for item in items:
        views.append(to_fallback_backfill_batch_view(item))
    return views


def sum_fallback_backfill_batch_view(view: FallbackBackfillBatchView) -> float:
    parsed_margin = float(view.margin)
    parsed_limit = int(view.limit_text)
    parsed_revision = int(view.revision_text)
    return parsed_margin + float(parsed_limit) + float(parsed_revision)


@dataclass
class FallbackBackfillBatchManager:
    """Moves fallback backfill batches through their life cycle and keeps a journal of what it did."""

    store: FallbackBackfillBatchStore
    validator: FallbackBackfillBatchValidator
    clock: Clock
    journal: list[str]
    engine: FallbackBackfillBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackBackfillBatchStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackBackfillBatchStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback backfill batch {code} not found")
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


def new_fallback_backfill_batch_manager(
    store: FallbackBackfillBatchStore,
    clock: Clock,
    flags: Registry,
) -> FallbackBackfillBatchManager:
    return FallbackBackfillBatchManager(
        store=store,
        validator=default_fallback_backfill_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_backfill_batch_engine(flags),
    )


def fallback_backfill_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_fallback_backfill_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-backfill-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_backfill_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_backfill_batch(score: float) -> str:
    """Names the band a fallback backfill batch score falls in."""
    if score < 37.0:
        return "low"
    if score < 50.7:
        return "high"
    if score < 84.3:
        return "elevated"
    if score < 88.0:
        return "minimal"
    return "watch"
