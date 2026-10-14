"""Fallback mapping tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackMappingTierStatus(StrEnum):
    """Where a fallback mapping tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackMappingTier:
    """The record of a fallback mapping tier and its current status."""

    code: str
    title: str
    threshold: float
    floor_value: float
    active: bool
    expires_at: int
    status: FallbackMappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMappingTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackMappingTierStatus) -> bool:
        match self.status:
            case FallbackMappingTierStatus.CREATED:
                return next_ == FallbackMappingTierStatus.PUBLISHED or next_ == FallbackMappingTierStatus.RETIRED
            case FallbackMappingTierStatus.VALIDATED:
                match next_:
                    case FallbackMappingTierStatus.PUBLISHED:
                        return True
                return False
            case FallbackMappingTierStatus.PUBLISHED:
                match next_:
                    case FallbackMappingTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) + self.threshold, 2)

    def copy(self) -> FallbackMappingTier:
        return FallbackMappingTier(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            floor_value=self.floor_value,
            active=self.active,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_mapping_tier(code: str, title: str) -> FallbackMappingTier:
    """Starts a fallback mapping tier in status created."""
    return FallbackMappingTier(
        code=code,
        title=title,
        threshold=0.0,
        floor_value=0.0,
        active=False,
        expires_at=0,
        status=FallbackMappingTierStatus.CREATED,
    )


class FallbackMappingTierRule(Protocol):
    """A rule a fallback mapping tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMappingTier) -> list[str]: ...


@dataclass
class FallbackMappingTierRequiredCodeRule:
    message: str

    def check(self, item: FallbackMappingTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMappingTierCodePrefixRule:
    prefix: str

    def check(self, item: FallbackMappingTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackMappingTierRequiredTitleRule:
    message: str

    def check(self, item: FallbackMappingTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMappingTierActiveGuardRule:
    limit: float

    def check(self, item: FallbackMappingTier) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackMappingTierCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMappingTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMappingTierValidator:
    """Runs every rule of a fallback mapping tier."""

    rules: list[FallbackMappingTierRule]

    def validate(self, item: FallbackMappingTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMappingTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMappingTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_mapping_tier_validator() -> FallbackMappingTierValidator:
    return FallbackMappingTierValidator(
        rules=[FallbackMappingTierRequiredCodeRule(message="fallback mapping tier needs this field"), FallbackMappingTierCodePrefixRule(prefix="OPS"), FallbackMappingTierRequiredTitleRule(message="fallback mapping tier needs a value"), FallbackMappingTierActiveGuardRule(limit=6.0), FallbackMappingTierCodeLengthRule(max_length=3600)],
    )


class FallbackMappingTierStore(Protocol):
    """Keeps fallback mapping tiers by code."""

    def find(self, code: str) -> FallbackMappingTier | None: ...

    def save(self, item: FallbackMappingTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMappingTier]: ...


@dataclass
class MemoryFallbackMappingTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMappingTier]
    order: list[str]

    def find(self, code: str) -> FallbackMappingTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMappingTier) -> None:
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

    def list(self) -> list[FallbackMappingTier]:
        out: list[FallbackMappingTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_mapping_tier_store() -> FallbackMappingTierStore:
    return MemoryFallbackMappingTierStore(items={}, order=[])


@dataclass
class CachedFallbackMappingTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMappingTierStore
    entries: dict[str, FallbackMappingTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMappingTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMappingTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMappingTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMappingTier]:
        return self.inner.list()


def new_cached_fallback_mapping_tier_store(
    inner: MemoryFallbackMappingTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackMappingTierStore:
    return CachedFallbackMappingTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMappingTierQuery:
    """Selects fallback mapping tiers. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMappingTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMappingTier]) -> list[FallbackMappingTier]:
        matched: list[FallbackMappingTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_mapping_tiers(
    store: FallbackMappingTierStore,
    query: FallbackMappingTierQuery,
) -> list[FallbackMappingTier]:
    return query.apply(store.list())


class FallbackMappingTierModifier(Protocol):
    """One step of the fallback mapping tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMappingTier, value: float) -> float: ...


@dataclass
class PercentFallbackMappingTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMappingTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackMappingTierExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: FallbackMappingTier, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RoundingFallbackMappingTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMappingTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackMappingTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackMappingTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackMappingTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMappingTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackMappingTierEngine:
    """Runs the fallback mapping tier steps in order and keeps a trace of each."""

    steps: list[FallbackMappingTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMappingTier) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackMappingTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_mapping_tier_engine() -> FallbackMappingTierEngine:
    return FallbackMappingTierEngine(
        steps=[PercentFallbackMappingTierAdjuster(percent=24.1), FallbackMappingTierExpiresAtOffsetAdjuster(weight=1.98), RoundingFallbackMappingTierAdjuster(step=5.0), MinimumFallbackMappingTierAdjuster(minimum=39.2), TieredFallbackMappingTierAdjuster(bounds=[5881.0, 9564.0], rates=[1.14, 0.85])],
        trace=[],
        floor=4.8,
        ceiling=20404.5,
    )


@dataclass
class FallbackMappingTierView:
    """How screens and exports show a fallback mapping tier."""

    code_text: str
    title: str
    threshold: str
    floor_value: str
    active: str
    expires_at: str
    status_label: str


def to_fallback_mapping_tier_view(item: FallbackMappingTier) -> FallbackMappingTierView:
    return FallbackMappingTierView(
        code_text=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        active=f"{item.active}",
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_mapping_tier_views(items: list[FallbackMappingTier]) -> list[FallbackMappingTierView]:
    views: list[FallbackMappingTierView] = []
    for item in items:
        views.append(to_fallback_mapping_tier_view(item))
    return views


def sum_fallback_mapping_tier_view(view: FallbackMappingTierView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_floor_value = float(view.floor_value)
    parsed_expires_at = int(view.expires_at)
    return parsed_threshold + parsed_floor_value + float(parsed_expires_at)


@dataclass
class FallbackMappingTierReport:
    """Totals of fallback mapping tiers by title."""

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


def build_fallback_mapping_tier_report(
    title: str,
    items: list[FallbackMappingTier],
    clock: Clock,
) -> FallbackMappingTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackMappingTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMappingTierService:
    """Moves fallback mapping tiers through their life cycle and keeps a journal of what it did."""

    store: FallbackMappingTierStore
    validator: FallbackMappingTierValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMappingTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMappingTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMappingTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping tier {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_mapping_tier_service(store: FallbackMappingTierStore, clock: Clock) -> FallbackMappingTierService:
    return FallbackMappingTierService(
        store=store,
        validator=default_fallback_mapping_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_mapping_tier_engine(),
    )


def fallback_mapping_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_fallback_mapping_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-mapping-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_mapping_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_fallback_mapping_tier(score: float) -> str:
    """Names the band a fallback mapping tier score falls in."""
    if score < 25.8:
        return "ok"
    if score < 61.7:
        return "minimal"
    if score < 85.5:
        return "watch"
    return "medium"
