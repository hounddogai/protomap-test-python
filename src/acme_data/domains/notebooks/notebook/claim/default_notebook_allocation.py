"""Default notebook allocations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultNotebookAllocationStatus(StrEnum):
    """Where a default notebook allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultNotebookAllocation:
    """One default notebook allocation, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    ends_at: int
    window_days: int
    category: str
    budget: float
    locale: str
    status: DefaultNotebookAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookAllocationStatus) -> bool:
        match self.status:
            case DefaultNotebookAllocationStatus.PROPOSED:
                return next_ == DefaultNotebookAllocationStatus.APPROVED or next_ == DefaultNotebookAllocationStatus.WITHDRAWN
            case DefaultNotebookAllocationStatus.APPROVED:
                match next_:
                    case DefaultNotebookAllocationStatus.REJECTED:
                        return True
                return False
            case DefaultNotebookAllocationStatus.REJECTED:
                return next_ == DefaultNotebookAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultNotebookAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.ends_at) + float(self.window_days), 2)

    def copy(self) -> DefaultNotebookAllocation:
        return DefaultNotebookAllocation(
            code=self.code,
            title=self.title,
            amount=self.amount,
            ends_at=self.ends_at,
            window_days=self.window_days,
            category=self.category,
            budget=self.budget,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_notebook_allocation(code: str, title: str) -> DefaultNotebookAllocation:
    """Starts a default notebook allocation in status proposed."""
    return DefaultNotebookAllocation(
        code=code,
        title=title,
        amount=0.0,
        ends_at=0,
        window_days=0,
        category="",
        budget=0.0,
        locale="",
        status=DefaultNotebookAllocationStatus.PROPOSED,
    )


class DefaultNotebookAllocationRule(Protocol):
    """A rule a default notebook allocation must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookAllocation) -> list[str]: ...


@dataclass
class DefaultNotebookAllocationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultNotebookAllocation) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultNotebookAllocationCodePrefixRule:
    prefix: str

    def check(self, item: DefaultNotebookAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultNotebookAllocationRequiredTitleRule:
    message: str

    def check(self, item: DefaultNotebookAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultNotebookAllocationValidator:
    """Runs every rule of a default notebook allocation."""

    rules: list[DefaultNotebookAllocationRule]

    def validate(self, item: DefaultNotebookAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultNotebookAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_allocation_validator() -> DefaultNotebookAllocationValidator:
    return DefaultNotebookAllocationValidator(
        rules=[DefaultNotebookAllocationWindowDaysRangeRule(min=64, max=255), DefaultNotebookAllocationCodePrefixRule(prefix="REF"), DefaultNotebookAllocationRequiredTitleRule(message="default notebook allocation needs this field")],
    )


class DefaultNotebookAllocationStore(Protocol):
    """Keeps default notebook allocations by code."""

    def find(self, code: str) -> DefaultNotebookAllocation | None: ...

    def save(self, item: DefaultNotebookAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookAllocation]: ...


@dataclass
class MemoryDefaultNotebookAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookAllocation]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookAllocation) -> None:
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

    def list(self) -> list[DefaultNotebookAllocation]:
        out: list[DefaultNotebookAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_allocation_store() -> DefaultNotebookAllocationStore:
    return MemoryDefaultNotebookAllocationStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookAllocationStore
    entries: dict[str, DefaultNotebookAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookAllocation]:
        return self.inner.list()


def new_cached_default_notebook_allocation_store(
    inner: MemoryDefaultNotebookAllocationStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookAllocationStore:
    return CachedDefaultNotebookAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookAllocationQuery:
    """Selects default notebook allocations. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookAllocation]) -> list[DefaultNotebookAllocation]:
        matched: list[DefaultNotebookAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_allocations(
    store: DefaultNotebookAllocationStore,
    query: DefaultNotebookAllocationQuery,
) -> list[DefaultNotebookAllocation]:
    return query.apply(store.list())


class DefaultNotebookAllocationFactor(Protocol):
    """One step of the default notebook allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultNotebookAllocation, value: float) -> float: ...


@dataclass
class MinimumDefaultNotebookAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultNotebookAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultNotebookAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultNotebookAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultNotebookAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultNotebookAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultNotebookAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultNotebookAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultNotebookAllocationEngine:
    """Runs the default notebook allocation steps in order and keeps a trace of each."""

    steps: list[DefaultNotebookAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultNotebookAllocation) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultNotebookAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_notebook_allocation_engine(flags: Registry) -> DefaultNotebookAllocationEngine:
    return DefaultNotebookAllocationEngine(
        steps=[MinimumDefaultNotebookAllocationAdjuster(minimum=21.2), PercentDefaultNotebookAllocationAdjuster(percent=15.7), FlaggedDefaultNotebookAllocationAdjuster(flags=flags, flag="default-notebook-allocation-strict", percent=0.4), TieredDefaultNotebookAllocationAdjuster(bounds=[332.0, 5007.0, 9461.0], rates=[1.02, 0.92, 1.02])],
        trace=[],
        floor=0.7,
        ceiling=29866.9,
    )


def probe_default_notebook_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-notebook-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_default_notebook_allocation(score: float) -> str:
    """Names the band a default notebook allocation score falls in."""
    if score < 22.0:
        return "high"
    if score < 64.0:
        return "critical"
    if score < 84.9:
        return "elevated"
    return "watch"
