"""Fallback replay adjustments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackReplayAdjustmentStatus(StrEnum):
    """Where a fallback replay adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackReplayAdjustment:
    """One fallback replay adjustment, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    approved: bool
    feature_name: str
    country: str
    summary: str
    limit: int
    column: str
    status: FallbackReplayAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayAdjustmentStatus) -> bool:
        match self.status:
            case FallbackReplayAdjustmentStatus.NEW:
                match next_:
                    case FallbackReplayAdjustmentStatus.QUEUED:
                        return True
                return False
            case FallbackReplayAdjustmentStatus.QUEUED:
                match next_:
                    case FallbackReplayAdjustmentStatus.RUNNING | FallbackReplayAdjustmentStatus.FAILED:
                        return True
                return False
            case FallbackReplayAdjustmentStatus.RUNNING:
                match next_:
                    case FallbackReplayAdjustmentStatus.DONE | FallbackReplayAdjustmentStatus.FAILED:
                        return True
                return False
            case FallbackReplayAdjustmentStatus.DONE:
                match next_:
                    case FallbackReplayAdjustmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackReplayAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> FallbackReplayAdjustment:
        return FallbackReplayAdjustment(
            code=self.code,
            title=self.title,
            phone=self.phone,
            approved=self.approved,
            feature_name=self.feature_name,
            country=self.country,
            summary=self.summary,
            limit=self.limit,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_fallback_replay_adjustment(code: str, title: str) -> FallbackReplayAdjustment:
    """Starts a fallback replay adjustment in status new."""
    return FallbackReplayAdjustment(
        code=code,
        title=title,
        phone="",
        approved=False,
        feature_name="",
        country="",
        summary="",
        limit=0,
        column="",
        status=FallbackReplayAdjustmentStatus.NEW,
    )


class FallbackReplayAdjustmentRule(Protocol):
    """A rule a fallback replay adjustment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayAdjustment) -> list[str]: ...


@dataclass
class FallbackReplayAdjustmentApprovedGuardRule:
    limit: int

    def check(self, item: FallbackReplayAdjustment) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class FallbackReplayAdjustmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: FallbackReplayAdjustment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackReplayAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: FallbackReplayAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: FallbackReplayAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackReplayAdjustmentRequiredFeatureNameRule:
    message: str

    def check(self, item: FallbackReplayAdjustment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayAdjustmentValidator:
    """Runs every rule of a fallback replay adjustment."""

    rules: list[FallbackReplayAdjustmentRule]

    def validate(self, item: FallbackReplayAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackReplayAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_adjustment_validator() -> FallbackReplayAdjustmentValidator:
    return FallbackReplayAdjustmentValidator(
        rules=[FallbackReplayAdjustmentApprovedGuardRule(limit=255), FallbackReplayAdjustmentFeatureNameLengthRule(max_length=1000), FallbackReplayAdjustmentRequiredTitleRule(message="fallback replay adjustment needs an entry"), FallbackReplayAdjustmentCodePrefixRule(prefix="Q"), FallbackReplayAdjustmentRequiredFeatureNameRule(message="fallback replay adjustment needs an entry")],
    )


class FallbackReplayAdjustmentStore(Protocol):
    """Keeps fallback replay adjustments by code."""

    def find(self, code: str) -> FallbackReplayAdjustment | None: ...

    def save(self, item: FallbackReplayAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackReplayAdjustment]: ...


@dataclass
class MemoryFallbackReplayAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackReplayAdjustment]
    order: list[str]

    def find(self, code: str) -> FallbackReplayAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackReplayAdjustment) -> None:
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

    def list(self) -> list[FallbackReplayAdjustment]:
        out: list[FallbackReplayAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_replay_adjustment_store() -> FallbackReplayAdjustmentStore:
    return MemoryFallbackReplayAdjustmentStore(items={}, order=[])


@dataclass
class CachedFallbackReplayAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackReplayAdjustmentStore
    entries: dict[str, FallbackReplayAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackReplayAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackReplayAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackReplayAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackReplayAdjustment]:
        return self.inner.list()


def new_cached_fallback_replay_adjustment_store(
    inner: MemoryFallbackReplayAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> FallbackReplayAdjustmentStore:
    return CachedFallbackReplayAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackReplayAdjustmentQuery:
    """Selects fallback replay adjustments. Empty fields match all."""

    country: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackReplayAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackReplayAdjustment]) -> list[FallbackReplayAdjustment]:
        matched: list[FallbackReplayAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_replay_adjustments(
    store: FallbackReplayAdjustmentStore,
    query: FallbackReplayAdjustmentQuery,
) -> list[FallbackReplayAdjustment]:
    return query.apply(store.list())


class FallbackReplayAdjustmentAdjuster(Protocol):
    """One step of the fallback replay adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackReplayAdjustment, value: float) -> float: ...


@dataclass
class PercentFallbackReplayAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackReplayAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackReplayAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackReplayAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryFallbackReplayAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: FallbackReplayAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackReplayAdjustmentLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: FallbackReplayAdjustment, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FallbackReplayAdjustmentEngine:
    """Runs the fallback replay adjustment steps in order and keeps a trace of each."""

    steps: list[FallbackReplayAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackReplayAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackReplayAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_replay_adjustment_engine() -> FallbackReplayAdjustmentEngine:
    return FallbackReplayAdjustmentEngine(
        steps=[PercentFallbackReplayAdjustmentAdjuster(percent=19.3), MinimumFallbackReplayAdjustmentAdjuster(minimum=5.9), CountryFallbackReplayAdjustmentAdjuster(factors={"east": 1.36, "central": 1.2, "north": 1.02}), FallbackReplayAdjustmentLimitOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=2.0,
        ceiling=18296.7,
    )


@dataclass
class FallbackReplayAdjustmentWorkflow:
    """Moves fallback replay adjustments through their life cycle and keeps a journal of what it did."""

    store: FallbackReplayAdjustmentStore
    validator: FallbackReplayAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: FallbackReplayAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackReplayAdjustmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackReplayAdjustmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay adjustment {code} not found")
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


def new_fallback_replay_adjustment_workflow(
    store: FallbackReplayAdjustmentStore,
    clock: Clock,
) -> FallbackReplayAdjustmentWorkflow:
    return FallbackReplayAdjustmentWorkflow(
        store=store,
        validator=default_fallback_replay_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_replay_adjustment_engine(),
    )


def fallback_replay_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_fallback_replay_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_replay_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_replay_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44907.0:
            break
        spent += amount
        accepted += 1
    return accepted
