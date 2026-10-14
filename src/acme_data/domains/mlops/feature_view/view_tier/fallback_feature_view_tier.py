"""Fallback feature view tiers: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.template.evaluation_schedule import evaluation_schedule_bucket
from acme_data.domains.mlops.evaluation.template.scheduled_evaluation_template import ScheduledEvaluationTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackFeatureViewTierStatus(StrEnum):
    """Where a fallback feature view tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackFeatureViewTier:
    """The record of a fallback feature view tier and its current status."""

    code: str
    name: str
    floor_value: float
    discount: float
    schema_version: int
    owner_id: str
    active: bool
    reviewer: str
    revision: int
    quantity: int
    status: FallbackFeatureViewTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackFeatureViewTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackFeatureViewTierStatus) -> bool:
        match self.status:
            case FallbackFeatureViewTierStatus.CREATED:
                match next_:
                    case FallbackFeatureViewTierStatus.VALIDATED | FallbackFeatureViewTierStatus.RETIRED:
                        return True
                return False
            case FallbackFeatureViewTierStatus.VALIDATED:
                return next_ == FallbackFeatureViewTierStatus.PUBLISHED or next_ == FallbackFeatureViewTierStatus.RETIRED
            case FallbackFeatureViewTierStatus.PUBLISHED:
                match next_:
                    case FallbackFeatureViewTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackFeatureViewTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback feature view tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'fallback feature view tier'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.discount - float(self.quantity), 2)

    def copy(self) -> FallbackFeatureViewTier:
        return FallbackFeatureViewTier(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            discount=self.discount,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            active=self.active,
            reviewer=self.reviewer,
            revision=self.revision,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_feature_view_tier(code: str, name: str) -> FallbackFeatureViewTier:
    """Starts a fallback feature view tier in status created."""
    return FallbackFeatureViewTier(
        code=code,
        name=name,
        floor_value=0.0,
        discount=0.0,
        schema_version=0,
        owner_id="",
        active=False,
        reviewer="",
        revision=0,
        quantity=0,
        status=FallbackFeatureViewTierStatus.CREATED,
    )


class FallbackFeatureViewTierRule(Protocol):
    """A rule a fallback feature view tier must pass. Check returns its problems, or none."""

    def check(self, item: FallbackFeatureViewTier) -> list[str]: ...


@dataclass
class FallbackFeatureViewTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackFeatureViewTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class FallbackFeatureViewTierRequiredReviewerRule:
    message: str

    def check(self, item: FallbackFeatureViewTier) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackFeatureViewTierRequiredNameRule:
    message: str

    def check(self, item: FallbackFeatureViewTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackFeatureViewTierCodePrefixRule:
    prefix: str

    def check(self, item: FallbackFeatureViewTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackFeatureViewTierDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackFeatureViewTier) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackFeatureViewTierValidator:
    """Runs every rule of a fallback feature view tier."""

    rules: list[FallbackFeatureViewTierRule]

    def validate(self, item: FallbackFeatureViewTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackFeatureViewTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackFeatureViewTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_feature_view_tier_validator() -> FallbackFeatureViewTierValidator:
    return FallbackFeatureViewTierValidator(
        rules=[FallbackFeatureViewTierAllowedCodeRule(allowed=[]), FallbackFeatureViewTierRequiredReviewerRule(message="fallback feature view tier needs this field"), FallbackFeatureViewTierRequiredNameRule(message="fallback feature view tier needs a value"), FallbackFeatureViewTierCodePrefixRule(prefix="Q"), FallbackFeatureViewTierDiscountRangeRule(min=0.1, max=742.5)],
    )


class FallbackFeatureViewTierStore(Protocol):
    """Keeps fallback feature view tiers by code."""

    def find(self, code: str) -> FallbackFeatureViewTier | None: ...

    def save(self, item: FallbackFeatureViewTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackFeatureViewTier]: ...


@dataclass
class MemoryFallbackFeatureViewTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackFeatureViewTier]
    order: list[str]

    def find(self, code: str) -> FallbackFeatureViewTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackFeatureViewTier) -> None:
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

    def list(self) -> list[FallbackFeatureViewTier]:
        out: list[FallbackFeatureViewTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_feature_view_tier_store() -> FallbackFeatureViewTierStore:
    return MemoryFallbackFeatureViewTierStore(items={}, order=[])


@dataclass
class CachedFallbackFeatureViewTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackFeatureViewTierStore
    entries: dict[str, FallbackFeatureViewTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackFeatureViewTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackFeatureViewTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackFeatureViewTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackFeatureViewTier]:
        return self.inner.list()


def new_cached_fallback_feature_view_tier_store(
    inner: MemoryFallbackFeatureViewTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackFeatureViewTierStore:
    return CachedFallbackFeatureViewTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackFeatureViewTierQuery:
    """Selects fallback feature view tiers. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackFeatureViewTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackFeatureViewTier]) -> list[FallbackFeatureViewTier]:
        matched: list[FallbackFeatureViewTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_feature_view_tiers(
    store: FallbackFeatureViewTierStore,
    query: FallbackFeatureViewTierQuery,
) -> list[FallbackFeatureViewTier]:
    return query.apply(store.list())


class FallbackFeatureViewTierModifier(Protocol):
    """One step of the fallback feature view tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackFeatureViewTier, value: float) -> float: ...


@dataclass
class CapFallbackFeatureViewTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackFeatureViewTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredFallbackFeatureViewTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackFeatureViewTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackFeatureViewTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackFeatureViewTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackFeatureViewTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackFeatureViewTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackFeatureViewTierEngine:
    """Runs the fallback feature view tier steps in order and keeps a trace of each."""

    steps: list[FallbackFeatureViewTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackFeatureViewTier) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[FallbackFeatureViewTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_feature_view_tier_engine() -> FallbackFeatureViewTierEngine:
    return FallbackFeatureViewTierEngine(
        steps=[CapFallbackFeatureViewTierAdjuster(cap=46860.0), TieredFallbackFeatureViewTierAdjuster(bounds=[2654.0, 4537.0, 5251.0, 5393.0], rates=[0.93, 1.13, 1.16, 0.88]), PercentFallbackFeatureViewTierAdjuster(percent=2.6), RoundingFallbackFeatureViewTierAdjuster(step=5.0)],
        trace=[],
        floor=4.8,
        ceiling=52060.9,
    )


@dataclass
class FallbackFeatureViewTierReport:
    """Totals of fallback feature view tiers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_feature_view_tier_report(
    title: str,
    items: list[FallbackFeatureViewTier],
    clock: Clock,
) -> FallbackFeatureViewTierReport:
    groups: dict[str, list[FallbackFeatureViewTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackFeatureViewTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return FallbackFeatureViewTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_feature_view_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_fallback_feature_view_tier_code(code: str) -> str:
    """Puts a fallback feature view tier code in its canonical FFVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FFVT-"):
        return clean
    return f"FFVT-{clean.replace(' ', '-')}"


def fallback_feature_view_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_scheduled_evaluation_templates_for_tier(items: list[ScheduledEvaluationTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_fallback_feature_view_tiers_from_template(
    items: list[ScheduledEvaluationTemplate],
) -> list[FallbackFeatureViewTier]:
    out: list[FallbackFeatureViewTier] = []
    for item in items:
        derived = new_fallback_feature_view_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_fallback_feature_view_tier(item: FallbackFeatureViewTier) -> str:
    return evaluation_schedule_bucket(item.weighted_load())
