"""Strict deployment windows: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.adjustment.adaptive_deployment_allocation import (
    AdaptiveDeploymentAllocation,
)
from acme_data.domains.mlops.deployment.adjustment.deployment_profile import normalize_deployment_profile_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictDeploymentWindowStatus(StrEnum):
    """Where a strict deployment window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictDeploymentWindow:
    """A strict deployment window. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    model_id: str
    owner_id: str
    notes: str
    currency: str
    title: str
    label: str
    minimum: float
    amount: float
    status: StrictDeploymentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentWindowStatus) -> bool:
        match self.status:
            case StrictDeploymentWindowStatus.PROPOSED:
                match next_:
                    case StrictDeploymentWindowStatus.APPROVED | StrictDeploymentWindowStatus.REJECTED:
                        return True
                return False
            case StrictDeploymentWindowStatus.APPROVED:
                return next_ == StrictDeploymentWindowStatus.WITHDRAWN
            case StrictDeploymentWindowStatus.REJECTED:
                match next_:
                    case StrictDeploymentWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDeploymentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict deployment window'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.cost * self.amount, 2)

    def copy(self) -> StrictDeploymentWindow:
        return StrictDeploymentWindow(
            code=self.code,
            name=self.name,
            cost=self.cost,
            model_id=self.model_id,
            owner_id=self.owner_id,
            notes=self.notes,
            currency=self.currency,
            title=self.title,
            label=self.label,
            minimum=self.minimum,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_deployment_window(code: str, name: str) -> StrictDeploymentWindow:
    """Starts a strict deployment window in status proposed."""
    return StrictDeploymentWindow(
        code=code,
        name=name,
        cost=0.0,
        model_id="",
        owner_id="",
        notes="",
        currency="",
        title="",
        label="",
        minimum=0.0,
        amount=0.0,
        status=StrictDeploymentWindowStatus.PROPOSED,
    )


class StrictDeploymentWindowRule(Protocol):
    """A rule a strict deployment window must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentWindow) -> list[str]: ...


@dataclass
class StrictDeploymentWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeploymentWindow) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class StrictDeploymentWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictDeploymentWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentWindowRequiredModelIdRule:
    message: str

    def check(self, item: StrictDeploymentWindow) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentWindowCodePrefixRule:
    prefix: str

    def check(self, item: StrictDeploymentWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDeploymentWindowModelIdLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentWindow) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentWindowValidator:
    """Runs every rule of a strict deployment window."""

    rules: list[StrictDeploymentWindowRule]

    def validate(self, item: StrictDeploymentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDeploymentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_window_validator() -> StrictDeploymentWindowValidator:
    return StrictDeploymentWindowValidator(
        rules=[StrictDeploymentWindowAmountRangeRule(min=6.2, max=617.1), StrictDeploymentWindowRequiredOwnerIdRule(message="strict deployment window needs an entry"), StrictDeploymentWindowRequiredModelIdRule(message="strict deployment window needs an entry"), StrictDeploymentWindowCodePrefixRule(prefix="REF"), StrictDeploymentWindowModelIdLengthRule(max_length=120)],
    )


class StrictDeploymentWindowStore(Protocol):
    """Keeps strict deployment windows by code."""

    def find(self, code: str) -> StrictDeploymentWindow | None: ...

    def save(self, item: StrictDeploymentWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentWindow]: ...


@dataclass
class MemoryStrictDeploymentWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentWindow]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentWindow) -> None:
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

    def list(self) -> list[StrictDeploymentWindow]:
        out: list[StrictDeploymentWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_window_store() -> StrictDeploymentWindowStore:
    return MemoryStrictDeploymentWindowStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentWindowStore
    entries: dict[str, StrictDeploymentWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentWindow]:
        return self.inner.list()


def new_cached_strict_deployment_window_store(
    inner: MemoryStrictDeploymentWindowStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentWindowStore:
    return CachedStrictDeploymentWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentWindowQuery:
    """Selects strict deployment windows. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentWindow]) -> list[StrictDeploymentWindow]:
        matched: list[StrictDeploymentWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_windows(
    store: StrictDeploymentWindowStore,
    query: StrictDeploymentWindowQuery,
) -> list[StrictDeploymentWindow]:
    return query.apply(store.list())


class StrictDeploymentWindowStep(Protocol):
    """One step of the strict deployment window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float: ...


@dataclass
class MinimumStrictDeploymentWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStrictDeploymentWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictDeploymentWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictDeploymentWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictDeploymentWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictDeploymentWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDeploymentWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictDeploymentWindowEngine:
    """Runs the strict deployment window steps in order and keeps a trace of each."""

    steps: list[StrictDeploymentWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictDeploymentWindow) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDeploymentWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_deployment_window_engine(flags: Registry) -> StrictDeploymentWindowEngine:
    return StrictDeploymentWindowEngine(
        steps=[MinimumStrictDeploymentWindowAdjuster(minimum=31.4), NameStrictDeploymentWindowAdjuster(factors={"online": 0.93}), PercentStrictDeploymentWindowAdjuster(percent=-3.3), CapStrictDeploymentWindowAdjuster(cap=11942.0), TieredStrictDeploymentWindowAdjuster(bounds=[3453.0, 4632.0], rates=[0.97, 0.82]), FlaggedStrictDeploymentWindowAdjuster(flags=flags, flag="strict-deployment-window-manual", percent=-0.8)],
        trace=[],
        floor=3.2,
        ceiling=20058.7,
    )


def strict_deployment_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78437.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78437.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_deployment_window(score: float) -> str:
    """Names the band a strict deployment window score falls in."""
    if score < 22.3:
        return "elevated"
    if score < 32.6:
        return "ok"
    return "critical"


def probe_strict_deployment_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-deployment-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_deployment_allocations_for_window(
    items: list[AdaptiveDeploymentAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_strict_deployment_windows_from_allocation(
    items: list[AdaptiveDeploymentAllocation],
) -> list[StrictDeploymentWindow]:
    out: list[StrictDeploymentWindow] = []
    for item in items:
        derived = new_strict_deployment_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_strict_deployment_window(item: StrictDeploymentWindow) -> str:
    return normalize_deployment_profile_code(item.code)
