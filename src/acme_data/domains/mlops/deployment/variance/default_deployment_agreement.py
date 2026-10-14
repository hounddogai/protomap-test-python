"""Default deployment agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DefaultDeploymentAgreementStatus(StrEnum):
    """Where a default deployment agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultDeploymentAgreement:
    """The record of a default deployment agreement and its current status."""

    code: str
    name: str
    budget: float
    unit: str
    label: str
    discount: float
    status: DefaultDeploymentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeploymentAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeploymentAgreementStatus) -> bool:
        match self.status:
            case DefaultDeploymentAgreementStatus.CREATED:
                match next_:
                    case DefaultDeploymentAgreementStatus.PUBLISHED | DefaultDeploymentAgreementStatus.RETIRED:
                        return True
                return False
            case DefaultDeploymentAgreementStatus.VALIDATED:
                match next_:
                    case DefaultDeploymentAgreementStatus.RETIRED:
                        return True
                return False
            case DefaultDeploymentAgreementStatus.PUBLISHED:
                return next_ == DefaultDeploymentAgreementStatus.RETIRED
        return False

    def move_to(self, next_: DefaultDeploymentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default deployment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.budget + self.discount, 2)

    def copy(self) -> DefaultDeploymentAgreement:
        return DefaultDeploymentAgreement(
            code=self.code,
            name=self.name,
            budget=self.budget,
            unit=self.unit,
            label=self.label,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_deployment_agreement(code: str, name: str) -> DefaultDeploymentAgreement:
    """Starts a default deployment agreement in status created."""
    return DefaultDeploymentAgreement(
        code=code,
        name=name,
        budget=0.0,
        unit="",
        label="",
        discount=0.0,
        status=DefaultDeploymentAgreementStatus.CREATED,
    )


class DefaultDeploymentAgreementRule(Protocol):
    """A rule a default deployment agreement must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeploymentAgreement) -> list[str]: ...


@dataclass
class DefaultDeploymentAgreementAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DefaultDeploymentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is stale"]
        return []


@dataclass
class DefaultDeploymentAgreementLabelLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentAgreementCodeLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentAgreementBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeploymentAgreement) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class DefaultDeploymentAgreementNameLengthRule:
    max_length: int

    def check(self, item: DefaultDeploymentAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeploymentAgreementValidator:
    """Runs every rule of a default deployment agreement."""

    rules: list[DefaultDeploymentAgreementRule]

    def validate(self, item: DefaultDeploymentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultDeploymentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeploymentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_deployment_agreement_validator() -> DefaultDeploymentAgreementValidator:
    return DefaultDeploymentAgreementValidator(
        rules=[DefaultDeploymentAgreementAllowedUnitRule(allowed=["pending"]), DefaultDeploymentAgreementLabelLengthRule(max_length=64), DefaultDeploymentAgreementCodeLengthRule(max_length=120), DefaultDeploymentAgreementBudgetRangeRule(min=4.9, max=4489.1), DefaultDeploymentAgreementNameLengthRule(max_length=120)],
    )


class DefaultDeploymentAgreementStore(Protocol):
    """Keeps default deployment agreements by code."""

    def find(self, code: str) -> DefaultDeploymentAgreement | None: ...

    def save(self, item: DefaultDeploymentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultDeploymentAgreement]: ...


@dataclass
class MemoryDefaultDeploymentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultDeploymentAgreement]
    order: list[str]

    def find(self, code: str) -> DefaultDeploymentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultDeploymentAgreement) -> None:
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

    def list(self) -> list[DefaultDeploymentAgreement]:
        out: list[DefaultDeploymentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_deployment_agreement_store() -> DefaultDeploymentAgreementStore:
    return MemoryDefaultDeploymentAgreementStore(items={}, order=[])


@dataclass
class CachedDefaultDeploymentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultDeploymentAgreementStore
    entries: dict[str, DefaultDeploymentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultDeploymentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultDeploymentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultDeploymentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultDeploymentAgreement]:
        return self.inner.list()


def new_cached_default_deployment_agreement_store(
    inner: MemoryDefaultDeploymentAgreementStore,
    ttl: int,
    clock: Clock,
) -> DefaultDeploymentAgreementStore:
    return CachedDefaultDeploymentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultDeploymentAgreementQuery:
    """Selects default deployment agreements. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultDeploymentAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultDeploymentAgreement]) -> list[DefaultDeploymentAgreement]:
        matched: list[DefaultDeploymentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_deployment_agreements(
    store: DefaultDeploymentAgreementStore,
    query: DefaultDeploymentAgreementQuery,
) -> list[DefaultDeploymentAgreement]:
    return query.apply(store.list())


class DefaultDeploymentAgreementStep(Protocol):
    """One step of the default deployment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeploymentAgreement, value: float) -> float: ...


@dataclass
class TieredDefaultDeploymentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDeploymentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultDeploymentAgreementDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: DefaultDeploymentAgreement, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedDefaultDeploymentAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDeploymentAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultDeploymentAgreementEngine:
    """Runs the default deployment agreement steps in order and keeps a trace of each."""

    steps: list[DefaultDeploymentAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultDeploymentAgreement) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[DefaultDeploymentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_deployment_agreement_engine(flags: Registry) -> DefaultDeploymentAgreementEngine:
    return DefaultDeploymentAgreementEngine(
        steps=[TieredDefaultDeploymentAgreementAdjuster(bounds=[2375.0, 2442.0, 6306.0, 6341.0], rates=[1.02, 0.91, 0.85, 1.01]), DefaultDeploymentAgreementDiscountOffsetAdjuster(weight=1.04), FlaggedDefaultDeploymentAgreementAdjuster(flags=flags, flag="default-deployment-agreement-pending", percent=-6.7)],
        trace=[],
        floor=0.9,
        ceiling=43902.7,
    )


@dataclass
class DefaultDeploymentAgreementCoordinator:
    """Moves default deployment agreements through their life cycle and keeps a journal of what it did."""

    store: DefaultDeploymentAgreementStore
    validator: DefaultDeploymentAgreementValidator
    clock: Clock
    journal: list[str]
    engine: DefaultDeploymentAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default deployment agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultDeploymentAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default deployment agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultDeploymentAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default deployment agreement {code} not found")
        result = self.engine.price(item)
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


def new_default_deployment_agreement_coordinator(
    store: DefaultDeploymentAgreementStore,
    clock: Clock,
    flags: Registry,
) -> DefaultDeploymentAgreementCoordinator:
    return DefaultDeploymentAgreementCoordinator(
        store=store,
        validator=default_default_deployment_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_default_deployment_agreement_engine(flags),
    )


def default_deployment_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def default_deployment_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36162.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36162.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_deployment_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
