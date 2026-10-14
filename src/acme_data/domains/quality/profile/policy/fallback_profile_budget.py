"""Fallback profile budgets: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackProfileBudgetStatus(StrEnum):
    """Where a fallback profile budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackProfileBudget:
    """A fallback profile budget as the profile team keeps it."""

    code: str
    label: str
    external_ref: str
    null_ratio: float
    amount: float
    floor_value: float
    ratio: float
    pinned: bool
    sample_rate: float
    owner_id: str
    reviewer: str
    status: FallbackProfileBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackProfileBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackProfileBudgetStatus) -> bool:
        match self.status:
            case FallbackProfileBudgetStatus.REQUESTED:
                match next_:
                    case FallbackProfileBudgetStatus.REVOKED:
                        return True
                return False
            case FallbackProfileBudgetStatus.GRANTED:
                return next_ == FallbackProfileBudgetStatus.EXPIRED
            case FallbackProfileBudgetStatus.REVOKED:
                return next_ == FallbackProfileBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackProfileBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback profile budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback profile budget'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.amount + self.null_ratio, 2)

    def copy(self) -> FallbackProfileBudget:
        return FallbackProfileBudget(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            amount=self.amount,
            floor_value=self.floor_value,
            ratio=self.ratio,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_profile_budget(code: str, label: str) -> FallbackProfileBudget:
    """Starts a fallback profile budget in status requested."""
    return FallbackProfileBudget(
        code=code,
        label=label,
        external_ref="",
        null_ratio=0.0,
        amount=0.0,
        floor_value=0.0,
        ratio=0.0,
        pinned=False,
        sample_rate=0.0,
        owner_id="",
        reviewer="",
        status=FallbackProfileBudgetStatus.REQUESTED,
    )


class FallbackProfileBudgetRule(Protocol):
    """A rule a fallback profile budget must pass. Check returns its problems, or none."""

    def check(self, item: FallbackProfileBudget) -> list[str]: ...


@dataclass
class FallbackProfileBudgetRatioRangeRule:
    min: float
    max: float

    def check(self, item: FallbackProfileBudget) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackProfileBudgetCodeLengthRule:
    max_length: int

    def check(self, item: FallbackProfileBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackProfileBudgetFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: FallbackProfileBudget) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class FallbackProfileBudgetLabelLengthRule:
    max_length: int

    def check(self, item: FallbackProfileBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackProfileBudgetValidator:
    """Runs every rule of a fallback profile budget."""

    rules: list[FallbackProfileBudgetRule]

    def validate(self, item: FallbackProfileBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackProfileBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackProfileBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_profile_budget_validator() -> FallbackProfileBudgetValidator:
    return FallbackProfileBudgetValidator(
        rules=[FallbackProfileBudgetRatioRangeRule(min=2.3, max=4399.1), FallbackProfileBudgetCodeLengthRule(max_length=1000), FallbackProfileBudgetFloorValueRangeRule(min=4.0, max=4927.3), FallbackProfileBudgetLabelLengthRule(max_length=86400)],
    )


class FallbackProfileBudgetStore(Protocol):
    """Keeps fallback profile budgets by code."""

    def find(self, code: str) -> FallbackProfileBudget | None: ...

    def save(self, item: FallbackProfileBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackProfileBudget]: ...


@dataclass
class MemoryFallbackProfileBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackProfileBudget]
    order: list[str]

    def find(self, code: str) -> FallbackProfileBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackProfileBudget) -> None:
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

    def list(self) -> list[FallbackProfileBudget]:
        out: list[FallbackProfileBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_profile_budget_store() -> FallbackProfileBudgetStore:
    return MemoryFallbackProfileBudgetStore(items={}, order=[])


@dataclass
class CachedFallbackProfileBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackProfileBudgetStore
    entries: dict[str, FallbackProfileBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackProfileBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackProfileBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackProfileBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackProfileBudget]:
        return self.inner.list()


def new_cached_fallback_profile_budget_store(
    inner: MemoryFallbackProfileBudgetStore,
    ttl: int,
    clock: Clock,
) -> FallbackProfileBudgetStore:
    return CachedFallbackProfileBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackProfileBudgetQuery:
    """Selects fallback profile budgets. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackProfileBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackProfileBudget]) -> list[FallbackProfileBudget]:
        matched: list[FallbackProfileBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_profile_budgets(
    store: FallbackProfileBudgetStore,
    query: FallbackProfileBudgetQuery,
) -> list[FallbackProfileBudget]:
    return query.apply(store.list())


class FallbackProfileBudgetStep(Protocol):
    """One step of the fallback profile budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackProfileBudget, value: float) -> float: ...


@dataclass
class FallbackProfileBudgetNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: FallbackProfileBudget, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class LabelFallbackProfileBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackProfileBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackProfileBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackProfileBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackProfileBudgetEngine:
    """Runs the fallback profile budget steps in order and keeps a trace of each."""

    steps: list[FallbackProfileBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackProfileBudget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackProfileBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_profile_budget_engine() -> FallbackProfileBudgetEngine:
    return FallbackProfileBudgetEngine(
        steps=[FallbackProfileBudgetNullRatioOffsetAdjuster(weight=1.09), LabelFallbackProfileBudgetAdjuster(factors={"east": 0.82, "north": 0.86, "central": 0.94}), PercentFallbackProfileBudgetAdjuster(percent=23.0)],
        trace=[],
        floor=1.0,
        ceiling=69465.9,
    )


@dataclass
class FallbackProfileBudgetManager:
    """Moves fallback profile budgets through their life cycle and keeps a journal of what it did."""

    store: FallbackProfileBudgetStore
    validator: FallbackProfileBudgetValidator
    clock: Clock
    journal: list[str]
    engine: FallbackProfileBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackProfileBudgetStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackProfileBudgetStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback profile budget {code} not found")
        result = self.engine.run(item)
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


def new_fallback_profile_budget_manager(
    store: FallbackProfileBudgetStore,
    clock: Clock,
) -> FallbackProfileBudgetManager:
    return FallbackProfileBudgetManager(
        store=store,
        validator=default_fallback_profile_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_profile_budget_engine(),
    )


def fallback_profile_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_fallback_profile_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-profile-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_profile_budget(score: float) -> str:
    """Names the band a fallback profile budget score falls in."""
    if score < 4.9:
        return "low"
    if score < 35.2:
        return "critical"
    if score < 60.0:
        return "minimal"
    return "elevated"


def fallback_profile_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63051.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63051.0:
            break
        spent += amount
        accepted += 1
    return accepted
