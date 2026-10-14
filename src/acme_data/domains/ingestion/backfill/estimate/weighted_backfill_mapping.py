"""Weighted backfill mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedBackfillMappingStatus(StrEnum):
    """Where a weighted backfill mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedBackfillMapping:
    """The record of a weighted backfill mapping and its current status."""

    code: str
    title: str
    dataset_id: str
    minimum: float
    drift: float
    attempts: int
    ends_at: int
    phone: str
    status: WeightedBackfillMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBackfillMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedBackfillMappingStatus) -> bool:
        match self.status:
            case WeightedBackfillMappingStatus.OPEN:
                return next_ == WeightedBackfillMappingStatus.IN_REVIEW or next_ == WeightedBackfillMappingStatus.RESOLVED
            case WeightedBackfillMappingStatus.IN_REVIEW:
                match next_:
                    case WeightedBackfillMappingStatus.REOPENED:
                        return True
                return False
            case WeightedBackfillMappingStatus.RESOLVED:
                match next_:
                    case WeightedBackfillMappingStatus.ARCHIVED:
                        return True
                return False
            case WeightedBackfillMappingStatus.REOPENED:
                return next_ == WeightedBackfillMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedBackfillMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted backfill mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted backfill mapping'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift * float(self.ends_at), 2)

    def copy(self) -> WeightedBackfillMapping:
        return WeightedBackfillMapping(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            drift=self.drift,
            attempts=self.attempts,
            ends_at=self.ends_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_backfill_mapping(code: str, title: str) -> WeightedBackfillMapping:
    """Starts a weighted backfill mapping in status open."""
    return WeightedBackfillMapping(
        code=code,
        title=title,
        dataset_id="",
        minimum=0.0,
        drift=0.0,
        attempts=0,
        ends_at=0,
        phone="",
        status=WeightedBackfillMappingStatus.OPEN,
    )


class WeightedBackfillMappingRule(Protocol):
    """A rule a weighted backfill mapping must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBackfillMapping) -> list[str]: ...


@dataclass
class WeightedBackfillMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBackfillMappingCodeLengthRule:
    max_length: int

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBackfillMappingPhoneLengthRule:
    max_length: int

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBackfillMappingTitleLengthRule:
    max_length: int

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBackfillMappingCodePrefixRule:
    prefix: str

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedBackfillMappingAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedBackfillMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class WeightedBackfillMappingValidator:
    """Runs every rule of a weighted backfill mapping."""

    rules: list[WeightedBackfillMappingRule]

    def validate(self, item: WeightedBackfillMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedBackfillMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBackfillMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_backfill_mapping_validator() -> WeightedBackfillMappingValidator:
    return WeightedBackfillMappingValidator(
        rules=[WeightedBackfillMappingDatasetIdLengthRule(max_length=80), WeightedBackfillMappingCodeLengthRule(max_length=32), WeightedBackfillMappingPhoneLengthRule(max_length=64), WeightedBackfillMappingTitleLengthRule(max_length=16), WeightedBackfillMappingCodePrefixRule(prefix="X"), WeightedBackfillMappingAllowedTitleRule(allowed=["manual", "regional"])],
    )


class WeightedBackfillMappingStore(Protocol):
    """Keeps weighted backfill mappings by code."""

    def find(self, code: str) -> WeightedBackfillMapping | None: ...

    def save(self, item: WeightedBackfillMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBackfillMapping]: ...


@dataclass
class MemoryWeightedBackfillMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBackfillMapping]
    order: list[str]

    def find(self, code: str) -> WeightedBackfillMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBackfillMapping) -> None:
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

    def list(self) -> list[WeightedBackfillMapping]:
        out: list[WeightedBackfillMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_backfill_mapping_store() -> WeightedBackfillMappingStore:
    return MemoryWeightedBackfillMappingStore(items={}, order=[])


@dataclass
class CachedWeightedBackfillMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBackfillMappingStore
    entries: dict[str, WeightedBackfillMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBackfillMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBackfillMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBackfillMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBackfillMapping]:
        return self.inner.list()


def new_cached_weighted_backfill_mapping_store(
    inner: MemoryWeightedBackfillMappingStore,
    ttl: int,
    clock: Clock,
) -> WeightedBackfillMappingStore:
    return CachedWeightedBackfillMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBackfillMappingQuery:
    """Selects weighted backfill mappings. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBackfillMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBackfillMapping]) -> list[WeightedBackfillMapping]:
        matched: list[WeightedBackfillMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_backfill_mappings(
    store: WeightedBackfillMappingStore,
    query: WeightedBackfillMappingQuery,
) -> list[WeightedBackfillMapping]:
    return query.apply(store.list())


class WeightedBackfillMappingModifier(Protocol):
    """One step of the weighted backfill mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float: ...


@dataclass
class CapWeightedBackfillMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedBackfillMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedBackfillMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedBackfillMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedBackfillMappingMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: WeightedBackfillMapping, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class WeightedBackfillMappingEngine:
    """Runs the weighted backfill mapping steps in order and keeps a trace of each."""

    steps: list[WeightedBackfillMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedBackfillMapping) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[WeightedBackfillMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_backfill_mapping_engine() -> WeightedBackfillMappingEngine:
    return WeightedBackfillMappingEngine(
        steps=[CapWeightedBackfillMappingAdjuster(cap=15702.0), MinimumWeightedBackfillMappingAdjuster(minimum=10.4), RoundingWeightedBackfillMappingAdjuster(step=0.05), TieredWeightedBackfillMappingAdjuster(bounds=[2931.0, 3123.0], rates=[1.11, 1.15]), WeightedBackfillMappingMinimumOffsetAdjuster(weight=1.18)],
        trace=[],
        floor=1.3,
        ceiling=70741.3,
    )


@dataclass
class WeightedBackfillMappingView:
    """How screens and exports show a weighted backfill mapping."""

    code: str
    title: str
    dataset_id: str
    minimum: str
    drift: str
    attempts: str
    ends_at: str
    phone_text: str
    status_label: str


def to_weighted_backfill_mapping_view(item: WeightedBackfillMapping) -> WeightedBackfillMappingView:
    return WeightedBackfillMappingView(
        code=item.code,
        title=item.title,
        dataset_id=item.dataset_id,
        minimum=format(item.minimum, ".2f"),
        drift=format(item.drift, ".2f"),
        attempts=str(item.attempts),
        ends_at=str(item.ends_at),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_backfill_mapping_views(items: list[WeightedBackfillMapping]) -> list[WeightedBackfillMappingView]:
    views: list[WeightedBackfillMappingView] = []
    for item in items:
        views.append(to_weighted_backfill_mapping_view(item))
    return views


def sum_weighted_backfill_mapping_view(view: WeightedBackfillMappingView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_drift = float(view.drift)
    parsed_attempts = int(view.attempts)
    return parsed_minimum + parsed_drift + float(parsed_attempts)


@dataclass
class WeightedBackfillMappingReport:
    """Totals of weighted backfill mappings by title."""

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


def build_weighted_backfill_mapping_report(
    title: str,
    items: list[WeightedBackfillMapping],
    clock: Clock,
) -> WeightedBackfillMappingReport:
    groups: dict[str, list[WeightedBackfillMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedBackfillMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return WeightedBackfillMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedBackfillMappingDesk:
    """Moves weighted backfill mappings through their life cycle and keeps a journal of what it did."""

    store: WeightedBackfillMappingStore
    validator: WeightedBackfillMappingValidator
    clock: Clock
    journal: list[str]
    engine: WeightedBackfillMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedBackfillMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedBackfillMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_backfill_mapping_desk(
    store: WeightedBackfillMappingStore,
    clock: Clock,
) -> WeightedBackfillMappingDesk:
    return WeightedBackfillMappingDesk(
        store=store,
        validator=default_weighted_backfill_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_backfill_mapping_engine(),
    )


def classify_weighted_backfill_mapping(score: float) -> str:
    """Names the band a weighted backfill mapping score falls in."""
    if score < 10.7:
        return "low"
    if score < 11.4:
        return "watch"
    if score < 14.1:
        return "medium"
    if score < 66.3:
        return "high"
    return "minimal"


def weighted_backfill_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_backfill_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85584.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85584.0:
            break
        spent += amount
        accepted += 1
    return accepted
