"""Consent budgets: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rule.access_request_plan import (
    AccessRequestPlan,
    classify_access_request_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsentBudgetStatus(StrEnum):
    """Where a consent budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsentBudget:
    """A consent budget. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    limit: int
    name: str
    active: bool
    sample_rate: float
    locale: str
    created_at: int
    ratio: float
    status: ConsentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentBudgetStatus) -> bool:
        match self.status:
            case ConsentBudgetStatus.CREATED:
                match next_:
                    case ConsentBudgetStatus.VALIDATED:
                        return True
                return False
            case ConsentBudgetStatus.VALIDATED:
                return next_ == ConsentBudgetStatus.RETIRED
            case ConsentBudgetStatus.PUBLISHED:
                return next_ == ConsentBudgetStatus.RETIRED
        return False

    def move_to(self, next_: ConsentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'consent budget'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.limit) + self.sample_rate, 2)

    def copy(self) -> ConsentBudget:
        return ConsentBudget(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            limit=self.limit,
            name=self.name,
            active=self.active,
            sample_rate=self.sample_rate,
            locale=self.locale,
            created_at=self.created_at,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_consent_budget(code: str, label: str) -> ConsentBudget:
    """Starts a consent budget in status created."""
    return ConsentBudget(
        code=code,
        label=label,
        row_count=0,
        limit=0,
        name="",
        active=False,
        sample_rate=0.0,
        locale="",
        created_at=0,
        ratio=0.0,
        status=ConsentBudgetStatus.CREATED,
    )


class ConsentBudgetRule(Protocol):
    """A rule a consent budget must pass. Check returns its problems, or none."""

    def check(self, item: ConsentBudget) -> list[str]: ...


@dataclass
class ConsentBudgetNameLengthRule:
    max_length: int

    def check(self, item: ConsentBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentBudgetAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConsentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class ConsentBudgetLocaleLengthRule:
    max_length: int

    def check(self, item: ConsentBudget) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentBudgetValidator:
    """Runs every rule of a consent budget."""

    rules: list[ConsentBudgetRule]

    def validate(self, item: ConsentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_budget_validator() -> ConsentBudgetValidator:
    return ConsentBudgetValidator(
        rules=[ConsentBudgetNameLengthRule(max_length=16), ConsentBudgetAllowedNameRule(allowed=[]), ConsentBudgetLocaleLengthRule(max_length=16)],
    )


class ConsentBudgetStore(Protocol):
    """Keeps consent budgets by code."""

    def find(self, code: str) -> ConsentBudget | None: ...

    def save(self, item: ConsentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentBudget]: ...


@dataclass
class MemoryConsentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentBudget]
    order: list[str]

    def find(self, code: str) -> ConsentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentBudget) -> None:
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

    def list(self) -> list[ConsentBudget]:
        out: list[ConsentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_budget_store() -> ConsentBudgetStore:
    return MemoryConsentBudgetStore(items={}, order=[])


@dataclass
class CachedConsentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentBudgetStore
    entries: dict[str, ConsentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentBudget]:
        return self.inner.list()


def new_cached_consent_budget_store(inner: MemoryConsentBudgetStore, ttl: int, clock: Clock) -> ConsentBudgetStore:
    return CachedConsentBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentBudgetQuery:
    """Selects consent budgets. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentBudget]) -> list[ConsentBudget]:
        matched: list[ConsentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_budgets(store: ConsentBudgetStore, query: ConsentBudgetQuery) -> list[ConsentBudget]:
    return query.apply(store.list())


class ConsentBudgetFactor(Protocol):
    """One step of the consent budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentBudget, value: float) -> float: ...


@dataclass
class ConsentBudgetRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ConsentBudget, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LocaleConsentBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ConsentBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConsentBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentBudgetEngine:
    """Runs the consent budget steps in order and keeps a trace of each."""

    steps: list[ConsentBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentBudget) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_budget_engine() -> ConsentBudgetEngine:
    return ConsentBudgetEngine(
        steps=[ConsentBudgetRatioOffsetAdjuster(weight=1.53), LocaleConsentBudgetAdjuster(factors={"online": 0.93, "north": 0.99, "central": 1.1}), TieredConsentBudgetAdjuster(bounds=[2462.0, 3435.0, 4422.0], rates=[0.88, 1.19, 0.91])],
        trace=[],
        floor=1.9,
        ceiling=54354.2,
    )


@dataclass
class ConsentBudgetManager:
    """Moves consent budgets through their life cycle and keeps a journal of what it did."""

    store: ConsentBudgetStore
    validator: ConsentBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ConsentBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent budget {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consent_budget_manager(store: ConsentBudgetStore, clock: Clock) -> ConsentBudgetManager:
    return ConsentBudgetManager(
        store=store,
        validator=default_consent_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_budget_engine(),
    )


def merge_consent_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_consent_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_plans_for_budget(items: list[AccessRequestPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_consent_budgets_from_plan(items: list[AccessRequestPlan]) -> list[ConsentBudget]:
    out: list[ConsentBudget] = []
    for item in items:
        derived = new_consent_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_consent_budget(item: ConsentBudget) -> str:
    return classify_access_request_plan(item.effective_value())
