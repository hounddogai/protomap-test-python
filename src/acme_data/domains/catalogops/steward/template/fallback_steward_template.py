"""Fallback steward templates: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackStewardTemplateStatus(StrEnum):
    """Where a fallback steward template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackStewardTemplate:
    """A fallback steward template as the steward team keeps it."""

    code: str
    title: str
    null_ratio: float
    version: int
    sequence: int
    schema_version: int
    duration_minutes: int
    retries: int
    status: FallbackStewardTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardTemplateStatus) -> bool:
        match self.status:
            case FallbackStewardTemplateStatus.OPEN:
                return next_ == FallbackStewardTemplateStatus.IN_REVIEW or next_ == FallbackStewardTemplateStatus.REOPENED
            case FallbackStewardTemplateStatus.IN_REVIEW:
                match next_:
                    case FallbackStewardTemplateStatus.RESOLVED:
                        return True
                return False
            case FallbackStewardTemplateStatus.RESOLVED:
                return next_ == FallbackStewardTemplateStatus.ARCHIVED
            case FallbackStewardTemplateStatus.REOPENED:
                match next_:
                    case FallbackStewardTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStewardTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.sequence) + float(self.duration_minutes), 2)

    def copy(self) -> FallbackStewardTemplate:
        return FallbackStewardTemplate(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            version=self.version,
            sequence=self.sequence,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_steward_template(code: str, title: str) -> FallbackStewardTemplate:
    """Starts a fallback steward template in status open."""
    return FallbackStewardTemplate(
        code=code,
        title=title,
        null_ratio=0.0,
        version=0,
        sequence=0,
        schema_version=0,
        duration_minutes=0,
        retries=0,
        status=FallbackStewardTemplateStatus.OPEN,
    )


class FallbackStewardTemplateStore(Protocol):
    """Keeps fallback steward templates by code."""

    def find(self, code: str) -> FallbackStewardTemplate | None: ...

    def save(self, item: FallbackStewardTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardTemplate]: ...


@dataclass
class MemoryFallbackStewardTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardTemplate]
    order: list[str]

    def find(self, code: str) -> FallbackStewardTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardTemplate) -> None:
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

    def list(self) -> list[FallbackStewardTemplate]:
        out: list[FallbackStewardTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_template_store() -> FallbackStewardTemplateStore:
    return MemoryFallbackStewardTemplateStore(items={}, order=[])


@dataclass
class CachedFallbackStewardTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardTemplateStore
    entries: dict[str, FallbackStewardTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardTemplate]:
        return self.inner.list()


def new_cached_fallback_steward_template_store(
    inner: MemoryFallbackStewardTemplateStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardTemplateStore:
    return CachedFallbackStewardTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardTemplateQuery:
    """Selects fallback steward templates. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardTemplate]) -> list[FallbackStewardTemplate]:
        matched: list[FallbackStewardTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_templates(
    store: FallbackStewardTemplateStore,
    query: FallbackStewardTemplateQuery,
) -> list[FallbackStewardTemplate]:
    return query.apply(store.list())


class FallbackStewardTemplateModifier(Protocol):
    """One step of the fallback steward template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStewardTemplate, value: float) -> float: ...


@dataclass
class RoundingFallbackStewardTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStewardTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackStewardTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStewardTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackStewardTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStewardTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackStewardTemplateEngine:
    """Runs the fallback steward template steps in order and keeps a trace of each."""

    steps: list[FallbackStewardTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStewardTemplate) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[FallbackStewardTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_steward_template_engine() -> FallbackStewardTemplateEngine:
    return FallbackStewardTemplateEngine(
        steps=[RoundingFallbackStewardTemplateAdjuster(step=0.25), TieredFallbackStewardTemplateAdjuster(bounds=[2247.0, 8198.0, 9657.0], rates=[0.88, 1.12, 1.16]), MinimumFallbackStewardTemplateAdjuster(minimum=26.1)],
        trace=[],
        floor=0.9,
        ceiling=38663.0,
    )


@dataclass
class FallbackStewardTemplateReport:
    """Totals of fallback steward templates by title."""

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


def build_fallback_steward_template_report(
    title: str,
    items: list[FallbackStewardTemplate],
    clock: Clock,
) -> FallbackStewardTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackStewardTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_steward_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_fallback_steward_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_steward_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-steward-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_steward_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51938.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51938.0:
            break
        spent += amount
        accepted += 1
    return accepted
