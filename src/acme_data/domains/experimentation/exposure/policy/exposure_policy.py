"""Exposure policies: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.exception.pending_experiment_exception import (
    PendingExperimentException,
)
from acme_data.domains.experimentation.experiment.exception.weighted_experiment_agreement import (
    classify_weighted_experiment_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExposurePolicyStatus(StrEnum):
    """Where a exposure policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExposurePolicy:
    """One exposure policy, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    created_at: int
    capacity: int
    revision: int
    country: str
    ceiling: float
    summary: str
    source: str
    status: ExposurePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposurePolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExposurePolicyStatus) -> bool:
        match self.status:
            case ExposurePolicyStatus.DRAFT:
                return next_ == ExposurePolicyStatus.ACTIVE or next_ == ExposurePolicyStatus.CLOSED
            case ExposurePolicyStatus.PENDING:
                return next_ == ExposurePolicyStatus.ACTIVE
            case ExposurePolicyStatus.ACTIVE:
                match next_:
                    case ExposurePolicyStatus.SUSPENDED | ExposurePolicyStatus.CLOSED:
                        return True
                return False
            case ExposurePolicyStatus.SUSPENDED:
                return next_ == ExposurePolicyStatus.CLOSED
        return False

    def move_to(self, next_: ExposurePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.attempts) - float(self.capacity), 2)

    def copy(self) -> ExposurePolicy:
        return ExposurePolicy(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            created_at=self.created_at,
            capacity=self.capacity,
            revision=self.revision,
            country=self.country,
            ceiling=self.ceiling,
            summary=self.summary,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_exposure_policy(code: str, label: str) -> ExposurePolicy:
    """Starts a exposure policy in status draft."""
    return ExposurePolicy(
        code=code,
        label=label,
        attempts=0,
        created_at=0,
        capacity=0,
        revision=0,
        country="",
        ceiling=0.0,
        summary="",
        source="",
        status=ExposurePolicyStatus.DRAFT,
    )


class ExposurePolicyRule(Protocol):
    """A rule a exposure policy must pass. Check returns its problems, or none."""

    def check(self, item: ExposurePolicy) -> list[str]: ...


@dataclass
class ExposurePolicyCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ExposurePolicy) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ExposurePolicyAllowedCountryRule:
    allowed: list[str]

    def check(self, item: ExposurePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is blocked"]
        return []


@dataclass
class ExposurePolicyRequiredLabelRule:
    message: str

    def check(self, item: ExposurePolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposurePolicyCountryLengthRule:
    max_length: int

    def check(self, item: ExposurePolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePolicyCodePrefixRule:
    prefix: str

    def check(self, item: ExposurePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposurePolicyCodeLengthRule:
    max_length: int

    def check(self, item: ExposurePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePolicyValidator:
    """Runs every rule of a exposure policy."""

    rules: list[ExposurePolicyRule]

    def validate(self, item: ExposurePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposurePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposurePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_policy_validator() -> ExposurePolicyValidator:
    return ExposurePolicyValidator(
        rules=[ExposurePolicyCapacityRangeRule(min=80, max=86400), ExposurePolicyAllowedCountryRule(allowed=["primary", "default"]), ExposurePolicyRequiredLabelRule(message="exposure policy needs this field"), ExposurePolicyCountryLengthRule(max_length=3600), ExposurePolicyCodePrefixRule(prefix="X"), ExposurePolicyCodeLengthRule(max_length=32)],
    )


class ExposurePolicyStore(Protocol):
    """Keeps exposure policies by code."""

    def find(self, code: str) -> ExposurePolicy | None: ...

    def save(self, item: ExposurePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposurePolicy]: ...


@dataclass
class MemoryExposurePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposurePolicy]
    order: list[str]

    def find(self, code: str) -> ExposurePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposurePolicy) -> None:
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

    def list(self) -> list[ExposurePolicy]:
        out: list[ExposurePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_policy_store() -> ExposurePolicyStore:
    return MemoryExposurePolicyStore(items={}, order=[])


@dataclass
class CachedExposurePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposurePolicyStore
    entries: dict[str, ExposurePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposurePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposurePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposurePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposurePolicy]:
        return self.inner.list()


def new_cached_exposure_policy_store(
    inner: MemoryExposurePolicyStore,
    ttl: int,
    clock: Clock,
) -> ExposurePolicyStore:
    return CachedExposurePolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposurePolicyQuery:
    """Selects exposure policies. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposurePolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposurePolicy]) -> list[ExposurePolicy]:
        matched: list[ExposurePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_policies(store: ExposurePolicyStore, query: ExposurePolicyQuery) -> list[ExposurePolicy]:
    return query.apply(store.list())


class ExposurePolicyStep(Protocol):
    """One step of the exposure policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposurePolicy, value: float) -> float: ...


@dataclass
class ExposurePolicyCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ExposurePolicy, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class CountryExposurePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExposurePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExposurePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposurePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExposurePolicyEngine:
    """Runs the exposure policy steps in order and keeps a trace of each."""

    steps: list[ExposurePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposurePolicy) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposurePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_policy_engine() -> ExposurePolicyEngine:
    return ExposurePolicyEngine(
        steps=[ExposurePolicyCeilingOffsetAdjuster(weight=0.75), CountryExposurePolicyAdjuster(factors={"east": 1.24}), TieredExposurePolicyAdjuster(bounds=[7193.0, 9473.0], rates=[0.82, 1.09])],
        trace=[],
        floor=0.3,
        ceiling=3019.2,
    )


def normalize_exposure_policy_code(code: str) -> str:
    """Puts a exposure policy code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def exposure_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78580.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78580.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_exposure_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_experiment_exceptions_for_policy(items: list[PendingExperimentException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_exposure_policies_from_exception(items: list[PendingExperimentException]) -> list[ExposurePolicy]:
    out: list[ExposurePolicy] = []
    for item in items:
        derived = new_exposure_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_exposure_policy(item: ExposurePolicy) -> str:
    return classify_weighted_experiment_agreement(item.weighted_total())
