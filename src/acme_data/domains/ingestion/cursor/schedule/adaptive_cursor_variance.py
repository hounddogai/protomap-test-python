"""Adaptive cursor variances: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.entry.cursor_entry import normalize_cursor_entry_code
from acme_data.domains.ingestion.cursor.entry.default_cursor_preference import DefaultCursorPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveCursorVarianceStatus(StrEnum):
    """Where a adaptive cursor variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveCursorVariance:
    """A adaptive cursor variance. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    approved: bool
    budget: float
    status: AdaptiveCursorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCursorVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCursorVarianceStatus) -> bool:
        match self.status:
            case AdaptiveCursorVarianceStatus.IDLE:
                return next_ == AdaptiveCursorVarianceStatus.WARMING or next_ == AdaptiveCursorVarianceStatus.READY
            case AdaptiveCursorVarianceStatus.WARMING:
                return next_ == AdaptiveCursorVarianceStatus.READY
            case AdaptiveCursorVarianceStatus.READY:
                return next_ == AdaptiveCursorVarianceStatus.DRAINING or next_ == AdaptiveCursorVarianceStatus.STOPPED
            case AdaptiveCursorVarianceStatus.DRAINING:
                return next_ == AdaptiveCursorVarianceStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveCursorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cursor variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.capacity) - self.budget, 2)

    def copy(self) -> AdaptiveCursorVariance:
        return AdaptiveCursorVariance(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            approved=self.approved,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_cursor_variance(code: str, title: str) -> AdaptiveCursorVariance:
    """Starts a adaptive cursor variance in status idle."""
    return AdaptiveCursorVariance(
        code=code,
        title=title,
        capacity=0,
        approved=False,
        budget=0.0,
        status=AdaptiveCursorVarianceStatus.IDLE,
    )


class AdaptiveCursorVarianceRule(Protocol):
    """A rule a adaptive cursor variance must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCursorVariance) -> list[str]: ...


@dataclass
class AdaptiveCursorVarianceApprovedGuardRule:
    limit: int

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        if item.approved and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while approved"]
        return []


@dataclass
class AdaptiveCursorVarianceRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCursorVarianceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCursorVarianceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCursorVarianceRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCursorVarianceBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCursorVariance) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCursorVarianceValidator:
    """Runs every rule of a adaptive cursor variance."""

    rules: list[AdaptiveCursorVarianceRule]

    def validate(self, item: AdaptiveCursorVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCursorVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCursorVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cursor_variance_validator() -> AdaptiveCursorVarianceValidator:
    return AdaptiveCursorVarianceValidator(
        rules=[AdaptiveCursorVarianceApprovedGuardRule(limit=120), AdaptiveCursorVarianceRequiredCodeRule(message="adaptive cursor variance needs an entry"), AdaptiveCursorVarianceCapacityRangeRule(min=1000, max=86400), AdaptiveCursorVarianceCodePrefixRule(prefix="Q"), AdaptiveCursorVarianceRequiredTitleRule(message="adaptive cursor variance needs an entry"), AdaptiveCursorVarianceBudgetRangeRule(min=7.7, max=1040.7)],
    )


class AdaptiveCursorVarianceStore(Protocol):
    """Keeps adaptive cursor variances by code."""

    def find(self, code: str) -> AdaptiveCursorVariance | None: ...

    def save(self, item: AdaptiveCursorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCursorVariance]: ...


@dataclass
class MemoryAdaptiveCursorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCursorVariance]
    order: list[str]

    def find(self, code: str) -> AdaptiveCursorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCursorVariance) -> None:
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

    def list(self) -> list[AdaptiveCursorVariance]:
        out: list[AdaptiveCursorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_cursor_variance_store() -> AdaptiveCursorVarianceStore:
    return MemoryAdaptiveCursorVarianceStore(items={}, order=[])


@dataclass
class CachedAdaptiveCursorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCursorVarianceStore
    entries: dict[str, AdaptiveCursorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCursorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCursorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCursorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCursorVariance]:
        return self.inner.list()


def new_cached_adaptive_cursor_variance_store(
    inner: MemoryAdaptiveCursorVarianceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCursorVarianceStore:
    return CachedAdaptiveCursorVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCursorVarianceQuery:
    """Selects adaptive cursor variances. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCursorVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCursorVariance]) -> list[AdaptiveCursorVariance]:
        matched: list[AdaptiveCursorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_cursor_variances(
    store: AdaptiveCursorVarianceStore,
    query: AdaptiveCursorVarianceQuery,
) -> list[AdaptiveCursorVariance]:
    return query.apply(store.list())


class AdaptiveCursorVarianceStep(Protocol):
    """One step of the adaptive cursor variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCursorVariance, value: float) -> float: ...


@dataclass
class RoundingAdaptiveCursorVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCursorVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveCursorVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCursorVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveCursorVarianceCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: AdaptiveCursorVariance, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class AdaptiveCursorVarianceEngine:
    """Runs the adaptive cursor variance steps in order and keeps a trace of each."""

    steps: list[AdaptiveCursorVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveCursorVariance) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCursorVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_cursor_variance_engine() -> AdaptiveCursorVarianceEngine:
    return AdaptiveCursorVarianceEngine(
        steps=[RoundingAdaptiveCursorVarianceAdjuster(step=0.5), MinimumAdaptiveCursorVarianceAdjuster(minimum=39.4), AdaptiveCursorVarianceCapacityOffsetAdjuster(weight=0.6)],
        trace=[],
        floor=3.5,
        ceiling=78630.0,
    )


@dataclass
class AdaptiveCursorVarianceView:
    """How screens and exports show a adaptive cursor variance."""

    code: str
    title_text: str
    capacity: str
    approved: str
    budget_text: str
    status_label: str


def to_adaptive_cursor_variance_view(item: AdaptiveCursorVariance) -> AdaptiveCursorVarianceView:
    return AdaptiveCursorVarianceView(
        code=truncate(item.code, 40),
        title_text=item.title,
        capacity=str(item.capacity),
        approved=f"{item.approved}",
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cursor_variance_views(items: list[AdaptiveCursorVariance]) -> list[AdaptiveCursorVarianceView]:
    views: list[AdaptiveCursorVarianceView] = []
    for item in items:
        views.append(to_adaptive_cursor_variance_view(item))
    return views


def sum_adaptive_cursor_variance_view(view: AdaptiveCursorVarianceView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_budget = float(view.budget_text)
    return float(parsed_capacity) + parsed_budget


@dataclass
class AdaptiveCursorVarianceService:
    """Moves adaptive cursor variances through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCursorVarianceStore
    validator: AdaptiveCursorVarianceValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCursorVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCursorVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCursorVarianceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive cursor variance {code} not found")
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


def new_adaptive_cursor_variance_service(
    store: AdaptiveCursorVarianceStore,
    clock: Clock,
) -> AdaptiveCursorVarianceService:
    return AdaptiveCursorVarianceService(
        store=store,
        validator=default_adaptive_cursor_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_cursor_variance_engine(),
    )


def probe_adaptive_cursor_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-cursor-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_cursor_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_default_cursor_preferences_for_variance(items: list[DefaultCursorPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_adaptive_cursor_variances_from_preference(
    items: list[DefaultCursorPreference],
) -> list[AdaptiveCursorVariance]:
    out: list[AdaptiveCursorVariance] = []
    for item in items:
        derived = new_adaptive_cursor_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_adaptive_cursor_variance(item: AdaptiveCursorVariance) -> str:
    return normalize_cursor_entry_code(item.code)
