"""Global dead letter reviews: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.manifests.batched_partition_plan_preference import (
    batched_partition_plan_preference_weight,
)
from acme_data.domains.streaming.partition_plan.manifests.legacy_partition_plan_budget import (
    LegacyPartitionPlanBudget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalDeadLetterReviewStatus(StrEnum):
    """Where a global dead letter review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalDeadLetterReview:
    """One global dead letter review, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    score: float
    starts_at: int
    version: int
    status: GlobalDeadLetterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterReviewStatus) -> bool:
        match self.status:
            case GlobalDeadLetterReviewStatus.IDLE:
                return next_ == GlobalDeadLetterReviewStatus.WARMING or next_ == GlobalDeadLetterReviewStatus.DRAINING
            case GlobalDeadLetterReviewStatus.WARMING:
                match next_:
                    case GlobalDeadLetterReviewStatus.DRAINING | GlobalDeadLetterReviewStatus.STOPPED:
                        return True
                return False
            case GlobalDeadLetterReviewStatus.READY:
                match next_:
                    case GlobalDeadLetterReviewStatus.DRAINING:
                        return True
                return False
            case GlobalDeadLetterReviewStatus.DRAINING:
                match next_:
                    case GlobalDeadLetterReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.version) * float(self.starts_at), 2)

    def copy(self) -> GlobalDeadLetterReview:
        return GlobalDeadLetterReview(
            code=self.code,
            name=self.name,
            region=self.region,
            score=self.score,
            starts_at=self.starts_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_dead_letter_review(code: str, name: str) -> GlobalDeadLetterReview:
    """Starts a global dead letter review in status idle."""
    return GlobalDeadLetterReview(
        code=code,
        name=name,
        region="",
        score=0.0,
        starts_at=0,
        version=0,
        status=GlobalDeadLetterReviewStatus.IDLE,
    )


class GlobalDeadLetterReviewRule(Protocol):
    """A rule a global dead letter review must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterReview) -> list[str]: ...


@dataclass
class GlobalDeadLetterReviewCodeLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterReviewScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalDeadLetterReview) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalDeadLetterReviewAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalDeadLetterReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class GlobalDeadLetterReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalDeadLetterReview) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeadLetterReviewValidator:
    """Runs every rule of a global dead letter review."""

    rules: list[GlobalDeadLetterReviewRule]

    def validate(self, item: GlobalDeadLetterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDeadLetterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_review_validator() -> GlobalDeadLetterReviewValidator:
    return GlobalDeadLetterReviewValidator(
        rules=[GlobalDeadLetterReviewCodeLengthRule(max_length=86400), GlobalDeadLetterReviewScoreRangeRule(min=5.3, max=2473.3), GlobalDeadLetterReviewAllowedNameRule(allowed=["rolling", "scheduled"]), GlobalDeadLetterReviewStartsAtRangeRule(min=80, max=1000)],
    )


class GlobalDeadLetterReviewStore(Protocol):
    """Keeps global dead letter reviews by code."""

    def find(self, code: str) -> GlobalDeadLetterReview | None: ...

    def save(self, item: GlobalDeadLetterReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDeadLetterReview]: ...


@dataclass
class MemoryGlobalDeadLetterReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDeadLetterReview]
    order: list[str]

    def find(self, code: str) -> GlobalDeadLetterReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDeadLetterReview) -> None:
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

    def list(self) -> list[GlobalDeadLetterReview]:
        out: list[GlobalDeadLetterReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_dead_letter_review_store() -> GlobalDeadLetterReviewStore:
    return MemoryGlobalDeadLetterReviewStore(items={}, order=[])


@dataclass
class CachedGlobalDeadLetterReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDeadLetterReviewStore
    entries: dict[str, GlobalDeadLetterReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDeadLetterReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDeadLetterReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDeadLetterReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDeadLetterReview]:
        return self.inner.list()


def new_cached_global_dead_letter_review_store(
    inner: MemoryGlobalDeadLetterReviewStore,
    ttl: int,
    clock: Clock,
) -> GlobalDeadLetterReviewStore:
    return CachedGlobalDeadLetterReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalDeadLetterReviewQuery:
    """Selects global dead letter reviews. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDeadLetterReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDeadLetterReview]) -> list[GlobalDeadLetterReview]:
        matched: list[GlobalDeadLetterReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_dead_letter_reviews(
    store: GlobalDeadLetterReviewStore,
    query: GlobalDeadLetterReviewQuery,
) -> list[GlobalDeadLetterReview]:
    return query.apply(store.list())


class GlobalDeadLetterReviewStep(Protocol):
    """One step of the global dead letter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float: ...


@dataclass
class TieredGlobalDeadLetterReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalDeadLetterReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalDeadLetterReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalDeadLetterReviewScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingGlobalDeadLetterReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeadLetterReviewEngine:
    """Runs the global dead letter review steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalDeadLetterReview) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalDeadLetterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_dead_letter_review_engine(flags: Registry) -> GlobalDeadLetterReviewEngine:
    return GlobalDeadLetterReviewEngine(
        steps=[TieredGlobalDeadLetterReviewAdjuster(bounds=[1478.0, 4932.0], rates=[0.87, 0.88]), FlaggedGlobalDeadLetterReviewAdjuster(flags=flags, flag="global-dead-letter-review-weighted", percent=9.7), MinimumGlobalDeadLetterReviewAdjuster(minimum=39.9), GlobalDeadLetterReviewScoreOffsetAdjuster(weight=0.8), RoundingGlobalDeadLetterReviewAdjuster(step=0.05)],
        trace=[],
        floor=4.4,
        ceiling=15888.2,
    )


@dataclass
class GlobalDeadLetterReviewCoordinator:
    """Moves global dead letter reviews through their life cycle and keeps a journal of what it did."""

    store: GlobalDeadLetterReviewStore
    validator: GlobalDeadLetterReviewValidator
    clock: Clock
    journal: list[str]
    engine: GlobalDeadLetterReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter review {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalDeadLetterReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalDeadLetterReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global dead letter review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_dead_letter_review_coordinator(
    store: GlobalDeadLetterReviewStore,
    clock: Clock,
    flags: Registry,
) -> GlobalDeadLetterReviewCoordinator:
    return GlobalDeadLetterReviewCoordinator(
        store=store,
        validator=default_global_dead_letter_review_validator(),
        clock=clock,
        journal=[],
        engine=default_global_dead_letter_review_engine(flags),
    )


def classify_global_dead_letter_review(score: float) -> str:
    """Names the band a global dead letter review score falls in."""
    if score < 11.1:
        return "minimal"
    if score < 19.4:
        return "low"
    if score < 83.4:
        return "medium"
    return "watch"


def normalize_global_dead_letter_review_code(code: str) -> str:
    """Puts a global dead letter review code in its canonical GDLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GDLR-"):
        return clean
    return f"GDLR-{clean.replace(' ', '-')}"


def global_dead_letter_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_legacy_partition_plan_budgets_for_review(items: list[LegacyPartitionPlanBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_dead_letter_reviews_from_budget(
    items: list[LegacyPartitionPlanBudget],
) -> list[GlobalDeadLetterReview]:
    out: list[GlobalDeadLetterReview] = []
    for item in items:
        derived = new_global_dead_letter_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_global_dead_letter_review(item: GlobalDeadLetterReview) -> float:
    return batched_partition_plan_preference_weight(2, True)
