"""Variant plans: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.agreement.experiment_request import (
    ExperimentRequest,
    experiment_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class VariantPlanStatus(StrEnum):
    """Where a variant plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class VariantPlan:
    """The record of a variant plan and its current status."""

    code: str
    name: str
    locale: str
    timezone: str
    accuracy: float
    weight: float
    capacity: int
    amount: float
    segment: str
    bytes_scanned: int
    maximum: float
    status: VariantPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: VariantPlanStatus) -> bool:
        match self.status:
            case VariantPlanStatus.PROPOSED:
                return next_ == VariantPlanStatus.WITHDRAWN
            case VariantPlanStatus.APPROVED:
                match next_:
                    case VariantPlanStatus.REJECTED | VariantPlanStatus.WITHDRAWN:
                        return True
                return False
            case VariantPlanStatus.REJECTED:
                return next_ == VariantPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: VariantPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.accuracy + float(self.capacity), 2)

    def copy(self) -> VariantPlan:
        return VariantPlan(
            code=self.code,
            name=self.name,
            locale=self.locale,
            timezone=self.timezone,
            accuracy=self.accuracy,
            weight=self.weight,
            capacity=self.capacity,
            amount=self.amount,
            segment=self.segment,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_variant_plan(code: str, name: str) -> VariantPlan:
    """Starts a variant plan in status proposed."""
    return VariantPlan(
        code=code,
        name=name,
        locale="",
        timezone="",
        accuracy=0.0,
        weight=0.0,
        capacity=0,
        amount=0.0,
        segment="",
        bytes_scanned=0,
        maximum=0.0,
        status=VariantPlanStatus.PROPOSED,
    )


class VariantPlanRule(Protocol):
    """A rule a variant plan must pass. Check returns its problems, or none."""

    def check(self, item: VariantPlan) -> list[str]: ...


@dataclass
class VariantPlanCodePrefixRule:
    prefix: str

    def check(self, item: VariantPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantPlanCapacityRangeRule:
    min: int
    max: int

    def check(self, item: VariantPlan) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantPlanRequiredNameRule:
    message: str

    def check(self, item: VariantPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantPlanTimezoneLengthRule:
    max_length: int

    def check(self, item: VariantPlan) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantPlanRequiredLocaleRule:
    message: str

    def check(self, item: VariantPlan) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantPlanRequiredTimezoneRule:
    message: str

    def check(self, item: VariantPlan) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantPlanValidator:
    """Runs every rule of a variant plan."""

    rules: list[VariantPlanRule]

    def validate(self, item: VariantPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_plan_validator() -> VariantPlanValidator:
    return VariantPlanValidator(
        rules=[VariantPlanCodePrefixRule(prefix="ACM"), VariantPlanCapacityRangeRule(min=120, max=3600), VariantPlanRequiredNameRule(message="variant plan needs a value"), VariantPlanTimezoneLengthRule(max_length=255), VariantPlanRequiredLocaleRule(message="variant plan needs an entry"), VariantPlanRequiredTimezoneRule(message="variant plan needs a value")],
    )


class VariantPlanStore(Protocol):
    """Keeps variant plans by code."""

    def find(self, code: str) -> VariantPlan | None: ...

    def save(self, item: VariantPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantPlan]: ...


@dataclass
class MemoryVariantPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantPlan]
    order: list[str]

    def find(self, code: str) -> VariantPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantPlan) -> None:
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

    def list(self) -> list[VariantPlan]:
        out: list[VariantPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_plan_store() -> VariantPlanStore:
    return MemoryVariantPlanStore(items={}, order=[])


@dataclass
class CachedVariantPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantPlanStore
    entries: dict[str, VariantPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantPlan]:
        return self.inner.list()


def new_cached_variant_plan_store(inner: MemoryVariantPlanStore, ttl: int, clock: Clock) -> VariantPlanStore:
    return CachedVariantPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantPlanQuery:
    """Selects variant plans. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantPlan]) -> list[VariantPlan]:
        matched: list[VariantPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_plans(store: VariantPlanStore, query: VariantPlanQuery) -> list[VariantPlan]:
    return query.apply(store.list())


class VariantPlanModifier(Protocol):
    """One step of the variant plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantPlan, value: float) -> float: ...


@dataclass
class TieredVariantPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumVariantPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocaleVariantPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: VariantPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantPlanEngine:
    """Runs the variant plan steps in order and keeps a trace of each."""

    steps: list[VariantPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantPlan) -> float:
        current = item.weighted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_plan_engine() -> VariantPlanEngine:
    return VariantPlanEngine(
        steps=[TieredVariantPlanAdjuster(bounds=[573.0, 3470.0, 4940.0], rates=[0.91, 0.8, 1.03]), MinimumVariantPlanAdjuster(minimum=8.4), LocaleVariantPlanAdjuster(factors={"retail": 1.04})],
        trace=[],
        floor=4.9,
        ceiling=52835.3,
    )


@dataclass
class VariantPlanManager:
    """Moves variant plans through their life cycle and keeps a journal of what it did."""

    store: VariantPlanStore
    validator: VariantPlanValidator
    clock: Clock
    journal: list[str]
    engine: VariantPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_variant_plan_manager(store: VariantPlanStore, clock: Clock) -> VariantPlanManager:
    return VariantPlanManager(
        store=store,
        validator=default_variant_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_plan_engine(),
    )


def merge_variant_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def variant_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93791.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93791.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_variant_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_experiment_requests_for_plan(items: list[ExperimentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_variant_plans_from_request(items: list[ExperimentRequest]) -> list[VariantPlan]:
    out: list[VariantPlan] = []
    for item in items:
        derived = new_variant_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_variant_plan(item: VariantPlan) -> float:
    return experiment_request_weight(6, True)
