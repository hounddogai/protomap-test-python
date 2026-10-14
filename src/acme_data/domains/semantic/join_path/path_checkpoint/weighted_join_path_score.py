"""Weighted join path scores: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.tier.scheduled_query_plan_tier import (
    ScheduledQueryPlanTier,
    normalize_scheduled_query_plan_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class WeightedJoinPathScoreStatus(StrEnum):
    """Where a weighted join path score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedJoinPathScore:
    """One weighted join path score, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    owner_team: str
    drift: float
    channel: str
    accuracy: float
    status: WeightedJoinPathScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedJoinPathScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedJoinPathScoreStatus) -> bool:
        match self.status:
            case WeightedJoinPathScoreStatus.CREATED:
                return next_ == WeightedJoinPathScoreStatus.VALIDATED or next_ == WeightedJoinPathScoreStatus.PUBLISHED
            case WeightedJoinPathScoreStatus.VALIDATED:
                match next_:
                    case WeightedJoinPathScoreStatus.PUBLISHED | WeightedJoinPathScoreStatus.RETIRED:
                        return True
                return False
            case WeightedJoinPathScoreStatus.PUBLISHED:
                match next_:
                    case WeightedJoinPathScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedJoinPathScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted join path score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted join path score'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.accuracy + self.drift, 2)

    def copy(self) -> WeightedJoinPathScore:
        return WeightedJoinPathScore(
            code=self.code,
            title=self.title,
            country=self.country,
            owner_team=self.owner_team,
            drift=self.drift,
            channel=self.channel,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_join_path_score(code: str, title: str) -> WeightedJoinPathScore:
    """Starts a weighted join path score in status created."""
    return WeightedJoinPathScore(
        code=code,
        title=title,
        country="",
        owner_team="",
        drift=0.0,
        channel="",
        accuracy=0.0,
        status=WeightedJoinPathScoreStatus.CREATED,
    )


class WeightedJoinPathScoreRule(Protocol):
    """A rule a weighted join path score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedJoinPathScore) -> list[str]: ...


@dataclass
class WeightedJoinPathScoreCountryLengthRule:
    max_length: int

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedJoinPathScoreCodePrefixRule:
    prefix: str

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedJoinPathScoreAllowedChannelRule:
    allowed: list[str]

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is inconsistent"]
        return []


@dataclass
class WeightedJoinPathScoreCodeLengthRule:
    max_length: int

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedJoinPathScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedJoinPathScoreRequiredTitleRule:
    message: str

    def check(self, item: WeightedJoinPathScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedJoinPathScoreValidator:
    """Runs every rule of a weighted join path score."""

    rules: list[WeightedJoinPathScoreRule]

    def validate(self, item: WeightedJoinPathScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedJoinPathScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedJoinPathScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_join_path_score_validator() -> WeightedJoinPathScoreValidator:
    return WeightedJoinPathScoreValidator(
        rules=[WeightedJoinPathScoreCountryLengthRule(max_length=32), WeightedJoinPathScoreCodePrefixRule(prefix="OPS"), WeightedJoinPathScoreAllowedChannelRule(allowed=[]), WeightedJoinPathScoreCodeLengthRule(max_length=1000), WeightedJoinPathScoreDriftRangeRule(min=6.1, max=747.6), WeightedJoinPathScoreRequiredTitleRule(message="weighted join path score needs an entry")],
    )


class WeightedJoinPathScoreStore(Protocol):
    """Keeps weighted join path scores by code."""

    def find(self, code: str) -> WeightedJoinPathScore | None: ...

    def save(self, item: WeightedJoinPathScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedJoinPathScore]: ...


@dataclass
class MemoryWeightedJoinPathScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedJoinPathScore]
    order: list[str]

    def find(self, code: str) -> WeightedJoinPathScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedJoinPathScore) -> None:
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

    def list(self) -> list[WeightedJoinPathScore]:
        out: list[WeightedJoinPathScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_join_path_score_store() -> WeightedJoinPathScoreStore:
    return MemoryWeightedJoinPathScoreStore(items={}, order=[])


@dataclass
class CachedWeightedJoinPathScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedJoinPathScoreStore
    entries: dict[str, WeightedJoinPathScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedJoinPathScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedJoinPathScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedJoinPathScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedJoinPathScore]:
        return self.inner.list()


def new_cached_weighted_join_path_score_store(
    inner: MemoryWeightedJoinPathScoreStore,
    ttl: int,
    clock: Clock,
) -> WeightedJoinPathScoreStore:
    return CachedWeightedJoinPathScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedJoinPathScoreQuery:
    """Selects weighted join path scores. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedJoinPathScore) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedJoinPathScore]) -> list[WeightedJoinPathScore]:
        matched: list[WeightedJoinPathScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_join_path_scores(
    store: WeightedJoinPathScoreStore,
    query: WeightedJoinPathScoreQuery,
) -> list[WeightedJoinPathScore]:
    return query.apply(store.list())


class WeightedJoinPathScoreFactor(Protocol):
    """One step of the weighted join path score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float: ...


@dataclass
class MinimumWeightedJoinPathScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedJoinPathScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedJoinPathScoreDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredWeightedJoinPathScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedJoinPathScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedJoinPathScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedJoinPathScoreEngine:
    """Runs the weighted join path score steps in order and keeps a trace of each."""

    steps: list[WeightedJoinPathScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedJoinPathScore) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedJoinPathScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_join_path_score_engine() -> WeightedJoinPathScoreEngine:
    return WeightedJoinPathScoreEngine(
        steps=[MinimumWeightedJoinPathScoreAdjuster(minimum=35.0), PercentWeightedJoinPathScoreAdjuster(percent=-3.5), WeightedJoinPathScoreDriftOffsetAdjuster(weight=1.13), TieredWeightedJoinPathScoreAdjuster(bounds=[1359.0, 5365.0], rates=[1.18, 0.89]), CapWeightedJoinPathScoreAdjuster(cap=40448.0)],
        trace=[],
        floor=3.7,
        ceiling=72748.6,
    )


def weighted_join_path_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_weighted_join_path_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_join_path_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49937.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49937.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_join_path_score(score: float) -> str:
    """Names the band a weighted join path score score falls in."""
    if score < 35.4:
        return "medium"
    if score < 52.4:
        return "critical"
    if score < 58.8:
        return "watch"
    if score < 77.8:
        return "minimal"
    return "high"


def summarize_scheduled_query_plan_tiers_for_score(items: list[ScheduledQueryPlanTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_join_path_scores_from_tier(items: list[ScheduledQueryPlanTier]) -> list[WeightedJoinPathScore]:
    out: list[WeightedJoinPathScore] = []
    for item in items:
        derived = new_weighted_join_path_score(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_weighted_join_path_score(item: WeightedJoinPathScore) -> str:
    return normalize_scheduled_query_plan_tier_code(item.code)
