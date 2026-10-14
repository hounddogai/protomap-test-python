"""Primary dimension scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_preference.adaptive_cache_entry_metric import (
    AdaptiveCacheEntryMetric,
)
from acme_data.domains.semantic.cache_entry.entry_preference.batched_cache_entry_metric import (
    batched_cache_entry_metric_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryDimensionScoreStatus(StrEnum):
    """Where a primary dimension score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryDimensionScore:
    """A primary dimension score. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    country: str
    grace_days: int
    null_ratio: float
    segment: str
    active: bool
    reviewer: str
    status: PrimaryDimensionScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionScoreStatus) -> bool:
        match self.status:
            case PrimaryDimensionScoreStatus.DRAFT:
                return next_ == PrimaryDimensionScoreStatus.ACTIVE or next_ == PrimaryDimensionScoreStatus.CLOSED
            case PrimaryDimensionScoreStatus.PENDING:
                match next_:
                    case PrimaryDimensionScoreStatus.CLOSED:
                        return True
                return False
            case PrimaryDimensionScoreStatus.ACTIVE:
                return next_ == PrimaryDimensionScoreStatus.SUSPENDED
            case PrimaryDimensionScoreStatus.SUSPENDED:
                return next_ == PrimaryDimensionScoreStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryDimensionScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary dimension score'} {self.code}"

    def effective_value(self) -> float:
        return round(self.null_ratio + float(self.grace_days), 2)

    def copy(self) -> PrimaryDimensionScore:
        return PrimaryDimensionScore(
            code=self.code,
            title=self.title,
            approved=self.approved,
            country=self.country,
            grace_days=self.grace_days,
            null_ratio=self.null_ratio,
            segment=self.segment,
            active=self.active,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_dimension_score(code: str, title: str) -> PrimaryDimensionScore:
    """Starts a primary dimension score in status draft."""
    return PrimaryDimensionScore(
        code=code,
        title=title,
        approved=False,
        country="",
        grace_days=0,
        null_ratio=0.0,
        segment="",
        active=False,
        reviewer="",
        status=PrimaryDimensionScoreStatus.DRAFT,
    )


class PrimaryDimensionScoreRule(Protocol):
    """A rule a primary dimension score must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionScore) -> list[str]: ...


@dataclass
class PrimaryDimensionScoreAllowedCountryRule:
    allowed: list[str]

    def check(self, item: PrimaryDimensionScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is missing"]
        return []


@dataclass
class PrimaryDimensionScoreRequiredTitleRule:
    message: str

    def check(self, item: PrimaryDimensionScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionScoreApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryDimensionScore) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryDimensionScoreRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDimensionScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionScoreValidator:
    """Runs every rule of a primary dimension score."""

    rules: list[PrimaryDimensionScoreRule]

    def validate(self, item: PrimaryDimensionScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDimensionScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_score_validator() -> PrimaryDimensionScoreValidator:
    return PrimaryDimensionScoreValidator(
        rules=[PrimaryDimensionScoreAllowedCountryRule(allowed=["scheduled", "lenient"]), PrimaryDimensionScoreRequiredTitleRule(message="primary dimension score needs this field"), PrimaryDimensionScoreApprovedGuardRule(limit=16), PrimaryDimensionScoreRequiredCodeRule(message="primary dimension score needs an entry")],
    )


class PrimaryDimensionScoreStore(Protocol):
    """Keeps primary dimension scores by code."""

    def find(self, code: str) -> PrimaryDimensionScore | None: ...

    def save(self, item: PrimaryDimensionScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDimensionScore]: ...


@dataclass
class MemoryPrimaryDimensionScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDimensionScore]
    order: list[str]

    def find(self, code: str) -> PrimaryDimensionScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDimensionScore) -> None:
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

    def list(self) -> list[PrimaryDimensionScore]:
        out: list[PrimaryDimensionScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dimension_score_store() -> PrimaryDimensionScoreStore:
    return MemoryPrimaryDimensionScoreStore(items={}, order=[])


@dataclass
class CachedPrimaryDimensionScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDimensionScoreStore
    entries: dict[str, PrimaryDimensionScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDimensionScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDimensionScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDimensionScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDimensionScore]:
        return self.inner.list()


def new_cached_primary_dimension_score_store(
    inner: MemoryPrimaryDimensionScoreStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDimensionScoreStore:
    return CachedPrimaryDimensionScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDimensionScoreQuery:
    """Selects primary dimension scores. Empty fields match all."""

    country: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDimensionScore) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDimensionScore]) -> list[PrimaryDimensionScore]:
        matched: list[PrimaryDimensionScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dimension_scores(
    store: PrimaryDimensionScoreStore,
    query: PrimaryDimensionScoreQuery,
) -> list[PrimaryDimensionScore]:
    return query.apply(store.list())


class PrimaryDimensionScoreModifier(Protocol):
    """One step of the primary dimension score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float: ...


@dataclass
class PercentPrimaryDimensionScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryDimensionScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryDimensionScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryDimensionScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryDimensionScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDimensionScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryDimensionScoreEngine:
    """Runs the primary dimension score steps in order and keeps a trace of each."""

    steps: list[PrimaryDimensionScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryDimensionScore) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryDimensionScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_dimension_score_engine(flags: Registry) -> PrimaryDimensionScoreEngine:
    return PrimaryDimensionScoreEngine(
        steps=[PercentPrimaryDimensionScoreAdjuster(percent=21.6), FlaggedPrimaryDimensionScoreAdjuster(flags=flags, flag="primary-dimension-score-lenient", percent=-8.2), CapPrimaryDimensionScoreAdjuster(cap=27636.0), MinimumPrimaryDimensionScoreAdjuster(minimum=32.6), TieredPrimaryDimensionScoreAdjuster(bounds=[1849.0, 9155.0], rates=[1.06, 1.03])],
        trace=[],
        floor=2.8,
        ceiling=33318.4,
    )


@dataclass
class PrimaryDimensionScoreView:
    """How screens and exports show a primary dimension score."""

    code: str
    title: str
    approved_text: str
    country_text: str
    grace_days: str
    null_ratio: str
    segment: str
    active_text: str
    reviewer: str
    status_label: str


def to_primary_dimension_score_view(item: PrimaryDimensionScore) -> PrimaryDimensionScoreView:
    return PrimaryDimensionScoreView(
        code=item.code,
        title=item.title,
        approved_text=f"{item.approved}",
        country_text=item.country,
        grace_days=str(item.grace_days),
        null_ratio=format(item.null_ratio, ".2f"),
        segment=truncate(item.segment, 64),
        active_text=f"{item.active}",
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_primary_dimension_score_views(items: list[PrimaryDimensionScore]) -> list[PrimaryDimensionScoreView]:
    views: list[PrimaryDimensionScoreView] = []
    for item in items:
        views.append(to_primary_dimension_score_view(item))
    return views


def sum_primary_dimension_score_view(view: PrimaryDimensionScoreView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_grace_days) + parsed_null_ratio


@dataclass
class PrimaryDimensionScoreService:
    """Moves primary dimension scores through their life cycle and keeps a journal of what it did."""

    store: PrimaryDimensionScoreStore
    validator: PrimaryDimensionScoreValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDimensionScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDimensionScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDimensionScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_dimension_score_service(
    store: PrimaryDimensionScoreStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryDimensionScoreService:
    return PrimaryDimensionScoreService(
        store=store,
        validator=default_primary_dimension_score_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_dimension_score_engine(flags),
    )


def merge_primary_dimension_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_dimension_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-dimension-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_dimension_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def primary_dimension_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_cache_entry_metrics_for_score(items: list[AdaptiveCacheEntryMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_primary_dimension_scores_from_metric(
    items: list[AdaptiveCacheEntryMetric],
) -> list[PrimaryDimensionScore]:
    out: list[PrimaryDimensionScore] = []
    for item in items:
        derived = new_primary_dimension_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_primary_dimension_score(item: PrimaryDimensionScore) -> float:
    return batched_cache_entry_metric_weight(1, True)
