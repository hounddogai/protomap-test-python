"""Fallback domain mappings: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_review.primary_certification_review import (
    PrimaryCertificationReview,
    primary_certification_review_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackDomainMappingStatus(StrEnum):
    """Where a fallback domain mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackDomainMapping:
    """The record of a fallback domain mapping and its current status."""

    code: str
    title: str
    floor_value: float
    discount: float
    score: float
    status: FallbackDomainMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDomainMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackDomainMappingStatus) -> bool:
        match self.status:
            case FallbackDomainMappingStatus.PROPOSED:
                match next_:
                    case FallbackDomainMappingStatus.WITHDRAWN:
                        return True
                return False
            case FallbackDomainMappingStatus.APPROVED:
                match next_:
                    case FallbackDomainMappingStatus.REJECTED:
                        return True
                return False
            case FallbackDomainMappingStatus.REJECTED:
                match next_:
                    case FallbackDomainMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDomainMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback domain mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(self.floor_value + self.score, 2)

    def copy(self) -> FallbackDomainMapping:
        return FallbackDomainMapping(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            discount=self.discount,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_domain_mapping(code: str, title: str) -> FallbackDomainMapping:
    """Starts a fallback domain mapping in status proposed."""
    return FallbackDomainMapping(
        code=code,
        title=title,
        floor_value=0.0,
        discount=0.0,
        score=0.0,
        status=FallbackDomainMappingStatus.PROPOSED,
    )


class FallbackDomainMappingRule(Protocol):
    """A rule a fallback domain mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDomainMapping) -> list[str]: ...


@dataclass
class FallbackDomainMappingTitleLengthRule:
    max_length: int

    def check(self, item: FallbackDomainMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDomainMappingRequiredCodeRule:
    message: str

    def check(self, item: FallbackDomainMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDomainMappingDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDomainMapping) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDomainMappingValidator:
    """Runs every rule of a fallback domain mapping."""

    rules: list[FallbackDomainMappingRule]

    def validate(self, item: FallbackDomainMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDomainMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDomainMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_domain_mapping_validator() -> FallbackDomainMappingValidator:
    return FallbackDomainMappingValidator(
        rules=[FallbackDomainMappingTitleLengthRule(max_length=255), FallbackDomainMappingRequiredCodeRule(message="fallback domain mapping needs this field"), FallbackDomainMappingDiscountRangeRule(min=5.0, max=4952.4)],
    )


class FallbackDomainMappingStore(Protocol):
    """Keeps fallback domain mappings by code."""

    def find(self, code: str) -> FallbackDomainMapping | None: ...

    def save(self, item: FallbackDomainMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDomainMapping]: ...


@dataclass
class MemoryFallbackDomainMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDomainMapping]
    order: list[str]

    def find(self, code: str) -> FallbackDomainMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDomainMapping) -> None:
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

    def list(self) -> list[FallbackDomainMapping]:
        out: list[FallbackDomainMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_domain_mapping_store() -> FallbackDomainMappingStore:
    return MemoryFallbackDomainMappingStore(items={}, order=[])


@dataclass
class CachedFallbackDomainMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDomainMappingStore
    entries: dict[str, FallbackDomainMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDomainMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDomainMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDomainMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDomainMapping]:
        return self.inner.list()


def new_cached_fallback_domain_mapping_store(
    inner: MemoryFallbackDomainMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackDomainMappingStore:
    return CachedFallbackDomainMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDomainMappingQuery:
    """Selects fallback domain mappings. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDomainMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDomainMapping]) -> list[FallbackDomainMapping]:
        matched: list[FallbackDomainMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_domain_mappings(
    store: FallbackDomainMappingStore,
    query: FallbackDomainMappingQuery,
) -> list[FallbackDomainMapping]:
    return query.apply(store.list())


class FallbackDomainMappingStep(Protocol):
    """One step of the fallback domain mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDomainMapping, value: float) -> float: ...


@dataclass
class FallbackDomainMappingFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentFallbackDomainMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackDomainMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackDomainMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackDomainMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFallbackDomainMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDomainMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackDomainMappingEngine:
    """Runs the fallback domain mapping steps in order and keeps a trace of each."""

    steps: list[FallbackDomainMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackDomainMapping) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDomainMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_domain_mapping_engine(flags: Registry) -> FallbackDomainMappingEngine:
    return FallbackDomainMappingEngine(
        steps=[FallbackDomainMappingFloorValueOffsetAdjuster(weight=0.24), PercentFallbackDomainMappingAdjuster(percent=-10.8), TieredFallbackDomainMappingAdjuster(bounds=[2064.0, 3690.0, 4182.0, 9302.0], rates=[0.89, 1.05, 0.86, 0.95]), FlaggedFallbackDomainMappingAdjuster(flags=flags, flag="fallback-domain-mapping-seasonal", percent=-7.1), RoundingFallbackDomainMappingAdjuster(step=1.0), CapFallbackDomainMappingAdjuster(cap=40965.0)],
        trace=[],
        floor=1.7,
        ceiling=24233.3,
    )


@dataclass
class FallbackDomainMappingView:
    """How screens and exports show a fallback domain mapping."""

    code: str
    title: str
    floor_value: str
    discount: str
    score: str
    status_label: str


def to_fallback_domain_mapping_view(item: FallbackDomainMapping) -> FallbackDomainMappingView:
    return FallbackDomainMappingView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        discount=format(item.discount, ".2f"),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_domain_mapping_views(items: list[FallbackDomainMapping]) -> list[FallbackDomainMappingView]:
    views: list[FallbackDomainMappingView] = []
    for item in items:
        views.append(to_fallback_domain_mapping_view(item))
    return views


def sum_fallback_domain_mapping_view(view: FallbackDomainMappingView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_discount = float(view.discount)
    parsed_score = float(view.score)
    return parsed_floor_value + parsed_discount + parsed_score


@dataclass
class FallbackDomainMappingReport:
    """Totals of fallback domain mappings by title."""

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


def build_fallback_domain_mapping_report(
    title: str,
    items: list[FallbackDomainMapping],
    clock: Clock,
) -> FallbackDomainMappingReport:
    groups: dict[str, list[FallbackDomainMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackDomainMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return FallbackDomainMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackDomainMappingManager:
    """Moves fallback domain mappings through their life cycle and keeps a journal of what it did."""

    store: FallbackDomainMappingStore
    validator: FallbackDomainMappingValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDomainMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDomainMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDomainMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback domain mapping {code} not found")
        result = self.engine.evaluate(item)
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


def new_fallback_domain_mapping_manager(
    store: FallbackDomainMappingStore,
    clock: Clock,
    flags: Registry,
) -> FallbackDomainMappingManager:
    return FallbackDomainMappingManager(
        store=store,
        validator=default_fallback_domain_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_domain_mapping_engine(flags),
    )


def merge_fallback_domain_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_domain_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_domain_mapping(score: float) -> str:
    """Names the band a fallback domain mapping score falls in."""
    if score < 75.7:
        return "ok"
    if score < 89.1:
        return "minimal"
    return "watch"


def summarize_primary_certification_reviews_for_mapping(
    items: list[PrimaryCertificationReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_fallback_domain_mappings_from_review(
    items: list[PrimaryCertificationReview],
) -> list[FallbackDomainMapping]:
    out: list[FallbackDomainMapping] = []
    for item in items:
        derived = new_fallback_domain_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_domain_mapping(item: FallbackDomainMapping) -> str:
    return primary_certification_review_bucket(item.projected_exposure())
