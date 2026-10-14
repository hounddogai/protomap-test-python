"""Regional exposure tiers: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.threshold.experiment_forecast import ExperimentForecast
from acme_data.domains.experimentation.experiment.threshold.experiment_reservation import (
    experiment_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalExposureTierStatus(StrEnum):
    """Where a regional exposure tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalExposureTier:
    """The record of a regional exposure tier and its current status."""

    code: str
    title: str
    null_ratio: float
    partition: str
    starts_at: int
    row_count: int
    feature_name: str
    accuracy: float
    archived: bool
    capacity: int
    status: RegionalExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExposureTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalExposureTierStatus) -> bool:
        match self.status:
            case RegionalExposureTierStatus.REQUESTED:
                return next_ == RegionalExposureTierStatus.GRANTED
            case RegionalExposureTierStatus.GRANTED:
                match next_:
                    case RegionalExposureTierStatus.REVOKED | RegionalExposureTierStatus.EXPIRED:
                        return True
                return False
            case RegionalExposureTierStatus.REVOKED:
                return next_ == RegionalExposureTierStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional exposure tier'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.accuracy - float(self.capacity), 2)

    def copy(self) -> RegionalExposureTier:
        return RegionalExposureTier(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            partition=self.partition,
            starts_at=self.starts_at,
            row_count=self.row_count,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            archived=self.archived,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_exposure_tier(code: str, title: str) -> RegionalExposureTier:
    """Starts a regional exposure tier in status requested."""
    return RegionalExposureTier(
        code=code,
        title=title,
        null_ratio=0.0,
        partition="",
        starts_at=0,
        row_count=0,
        feature_name="",
        accuracy=0.0,
        archived=False,
        capacity=0,
        status=RegionalExposureTierStatus.REQUESTED,
    )


class RegionalExposureTierRule(Protocol):
    """A rule a regional exposure tier must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExposureTier) -> list[str]: ...


@dataclass
class RegionalExposureTierCodePrefixRule:
    prefix: str

    def check(self, item: RegionalExposureTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalExposureTierCodeLengthRule:
    max_length: int

    def check(self, item: RegionalExposureTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExposureTierPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalExposureTier) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExposureTierTitleLengthRule:
    max_length: int

    def check(self, item: RegionalExposureTier) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExposureTierRequiredFeatureNameRule:
    message: str

    def check(self, item: RegionalExposureTier) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExposureTierAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RegionalExposureTier) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RegionalExposureTierValidator:
    """Runs every rule of a regional exposure tier."""

    rules: list[RegionalExposureTierRule]

    def validate(self, item: RegionalExposureTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExposureTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExposureTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_exposure_tier_validator() -> RegionalExposureTierValidator:
    return RegionalExposureTierValidator(
        rules=[RegionalExposureTierCodePrefixRule(prefix="REF"), RegionalExposureTierCodeLengthRule(max_length=255), RegionalExposureTierPartitionLengthRule(max_length=255), RegionalExposureTierTitleLengthRule(max_length=16), RegionalExposureTierRequiredFeatureNameRule(message="regional exposure tier needs this field"), RegionalExposureTierAccuracyRangeRule(min=7.5, max=2846.3)],
    )


class RegionalExposureTierStore(Protocol):
    """Keeps regional exposure tiers by code."""

    def find(self, code: str) -> RegionalExposureTier | None: ...

    def save(self, item: RegionalExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExposureTier]: ...


@dataclass
class MemoryRegionalExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExposureTier]
    order: list[str]

    def find(self, code: str) -> RegionalExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExposureTier) -> None:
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

    def list(self) -> list[RegionalExposureTier]:
        out: list[RegionalExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_exposure_tier_store() -> RegionalExposureTierStore:
    return MemoryRegionalExposureTierStore(items={}, order=[])


@dataclass
class CachedRegionalExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExposureTierStore
    entries: dict[str, RegionalExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExposureTier]:
        return self.inner.list()


def new_cached_regional_exposure_tier_store(
    inner: MemoryRegionalExposureTierStore,
    ttl: int,
    clock: Clock,
) -> RegionalExposureTierStore:
    return CachedRegionalExposureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExposureTierQuery:
    """Selects regional exposure tiers. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExposureTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExposureTier]) -> list[RegionalExposureTier]:
        matched: list[RegionalExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_exposure_tiers(
    store: RegionalExposureTierStore,
    query: RegionalExposureTierQuery,
) -> list[RegionalExposureTier]:
    return query.apply(store.list())


class RegionalExposureTierAdjuster(Protocol):
    """One step of the regional exposure tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExposureTier, value: float) -> float: ...


@dataclass
class PercentRegionalExposureTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalExposureTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRegionalExposureTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalExposureTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalExposureTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExposureTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalExposureTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExposureTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalExposureTierStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RegionalExposureTier, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class RegionalExposureTierEngine:
    """Runs the regional exposure tier steps in order and keeps a trace of each."""

    steps: list[RegionalExposureTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalExposureTier) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalExposureTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_exposure_tier_engine(flags: Registry) -> RegionalExposureTierEngine:
    return RegionalExposureTierEngine(
        steps=[PercentRegionalExposureTierAdjuster(percent=-21.4), TitleRegionalExposureTierAdjuster(factors={"east": 1.08}), FlaggedRegionalExposureTierAdjuster(flags=flags, flag="regional-exposure-tier-rolling", percent=-6.1), CapRegionalExposureTierAdjuster(cap=31217.0), RegionalExposureTierStartsAtOffsetAdjuster(weight=1.85)],
        trace=[],
        floor=0.9,
        ceiling=95884.3,
    )


@dataclass
class RegionalExposureTierReport:
    """Totals of regional exposure tiers by title."""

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


def build_regional_exposure_tier_report(
    title: str,
    items: list[RegionalExposureTier],
    clock: Clock,
) -> RegionalExposureTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalExposureTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalExposureTierManager:
    """Moves regional exposure tiers through their life cycle and keeps a journal of what it did."""

    store: RegionalExposureTierStore
    validator: RegionalExposureTierValidator
    clock: Clock
    journal: list[str]
    engine: RegionalExposureTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional exposure tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalExposureTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional exposure tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalExposureTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional exposure tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_exposure_tier_manager(
    store: RegionalExposureTierStore,
    clock: Clock,
    flags: Registry,
) -> RegionalExposureTierManager:
    return RegionalExposureTierManager(
        store=store,
        validator=default_regional_exposure_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_exposure_tier_engine(flags),
    )


def classify_regional_exposure_tier(score: float) -> str:
    """Names the band a regional exposure tier score falls in."""
    if score < 36.8:
        return "high"
    if score < 49.3:
        return "critical"
    if score < 88.9:
        return "medium"
    return "minimal"


def regional_exposure_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def regional_exposure_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7683.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7683.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_exposure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_forecasts_for_tier(items: list[ExperimentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_regional_exposure_tiers_from_forecast(items: list[ExperimentForecast]) -> list[RegionalExposureTier]:
    out: list[RegionalExposureTier] = []
    for item in items:
        derived = new_regional_exposure_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_regional_exposure_tier(item: RegionalExposureTier) -> float:
    return experiment_reservation_weight(2, True)
