"""Backfill estimates: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BackfillEstimateStatus(StrEnum):
    """Where a backfill estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillEstimate:
    """One backfill estimate, with what the planners need to act on it."""

    code: str
    name: str
    score: float
    limit: int
    archived: bool
    grace_days: int
    updated_at: int
    status: BackfillEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillEstimateStatus) -> bool:
        match self.status:
            case BackfillEstimateStatus.CREATED:
                match next_:
                    case BackfillEstimateStatus.RETIRED:
                        return True
                return False
            case BackfillEstimateStatus.VALIDATED:
                return next_ == BackfillEstimateStatus.PUBLISHED or next_ == BackfillEstimateStatus.RETIRED
            case BackfillEstimateStatus.PUBLISHED:
                match next_:
                    case BackfillEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.grace_days) * self.score, 2)

    def copy(self) -> BackfillEstimate:
        return BackfillEstimate(
            code=self.code,
            name=self.name,
            score=self.score,
            limit=self.limit,
            archived=self.archived,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_estimate(code: str, name: str) -> BackfillEstimate:
    """Starts a backfill estimate in status created."""
    return BackfillEstimate(
        code=code,
        name=name,
        score=0.0,
        limit=0,
        archived=False,
        grace_days=0,
        updated_at=0,
        status=BackfillEstimateStatus.CREATED,
    )


class BackfillEstimateRule(Protocol):
    """A rule a backfill estimate must pass. Check returns its problems, or none."""

    def check(self, item: BackfillEstimate) -> list[str]: ...


@dataclass
class BackfillEstimateRequiredCodeRule:
    message: str

    def check(self, item: BackfillEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillEstimateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BackfillEstimate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillEstimateCodeLengthRule:
    max_length: int

    def check(self, item: BackfillEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillEstimateValidator:
    """Runs every rule of a backfill estimate."""

    rules: list[BackfillEstimateRule]

    def validate(self, item: BackfillEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_estimate_validator() -> BackfillEstimateValidator:
    return BackfillEstimateValidator(
        rules=[BackfillEstimateRequiredCodeRule(message="backfill estimate needs this field"), BackfillEstimateUpdatedAtRangeRule(min=3600, max=3600), BackfillEstimateCodeLengthRule(max_length=120)],
    )


class BackfillEstimateStore(Protocol):
    """Keeps backfill estimates by code."""

    def find(self, code: str) -> BackfillEstimate | None: ...

    def save(self, item: BackfillEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillEstimate]: ...


@dataclass
class MemoryBackfillEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillEstimate]
    order: list[str]

    def find(self, code: str) -> BackfillEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillEstimate) -> None:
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

    def list(self) -> list[BackfillEstimate]:
        out: list[BackfillEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_estimate_store() -> BackfillEstimateStore:
    return MemoryBackfillEstimateStore(items={}, order=[])


@dataclass
class CachedBackfillEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillEstimateStore
    entries: dict[str, BackfillEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillEstimate]:
        return self.inner.list()


def new_cached_backfill_estimate_store(
    inner: MemoryBackfillEstimateStore,
    ttl: int,
    clock: Clock,
) -> BackfillEstimateStore:
    return CachedBackfillEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillEstimateQuery:
    """Selects backfill estimates. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillEstimate]) -> list[BackfillEstimate]:
        matched: list[BackfillEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_estimates(store: BackfillEstimateStore, query: BackfillEstimateQuery) -> list[BackfillEstimate]:
    return query.apply(store.list())


class BackfillEstimateModifier(Protocol):
    """One step of the backfill estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillEstimate, value: float) -> float: ...


@dataclass
class NameBackfillEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BackfillEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBackfillEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BackfillEstimateGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: BackfillEstimate, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class MinimumBackfillEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BackfillEstimateEngine:
    """Runs the backfill estimate steps in order and keeps a trace of each."""

    steps: list[BackfillEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillEstimate) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_estimate_engine() -> BackfillEstimateEngine:
    return BackfillEstimateEngine(
        steps=[NameBackfillEstimateAdjuster(factors={"online": 0.79}), TieredBackfillEstimateAdjuster(bounds=[3608.0, 4556.0, 7862.0], rates=[1.13, 1.19, 0.84]), BackfillEstimateGraceDaysOffsetAdjuster(weight=1.16), MinimumBackfillEstimateAdjuster(minimum=9.2)],
        trace=[],
        floor=0.6,
        ceiling=53573.5,
    )


@dataclass
class BackfillEstimateView:
    """How screens and exports show a backfill estimate."""

    code_text: str
    name: str
    score: str
    limit: str
    archived: str
    grace_days_text: str
    updated_at: str
    status_label: str


def to_backfill_estimate_view(item: BackfillEstimate) -> BackfillEstimateView:
    return BackfillEstimateView(
        code_text=item.code,
        name=truncate(item.name, 40),
        score=format(item.score, ".2f"),
        limit=str(item.limit),
        archived=f"{item.archived}",
        grace_days_text=str(item.grace_days),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_estimate_views(items: list[BackfillEstimate]) -> list[BackfillEstimateView]:
    views: list[BackfillEstimateView] = []
    for item in items:
        views.append(to_backfill_estimate_view(item))
    return views


def sum_backfill_estimate_view(view: BackfillEstimateView) -> float:
    parsed_score = float(view.score)
    parsed_limit = int(view.limit)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_score + float(parsed_limit) + float(parsed_grace_days)


@dataclass
class BackfillEstimateManager:
    """Moves backfill estimates through their life cycle and keeps a journal of what it did."""

    store: BackfillEstimateStore
    validator: BackfillEstimateValidator
    clock: Clock
    journal: list[str]
    engine: BackfillEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill estimate {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_backfill_estimate_manager(store: BackfillEstimateStore, clock: Clock) -> BackfillEstimateManager:
    return BackfillEstimateManager(
        store=store,
        validator=default_backfill_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_estimate_engine(),
    )


def merge_backfill_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_backfill_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_backfill_estimate(score: float) -> str:
    """Names the band a backfill estimate score falls in."""
    if score < 9.3:
        return "low"
    if score < 32.4:
        return "high"
    return "minimal"
