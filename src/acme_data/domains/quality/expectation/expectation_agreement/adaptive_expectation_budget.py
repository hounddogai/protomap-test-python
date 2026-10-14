"""Adaptive expectation budgets: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_score.pending_rule_set_budget import pending_rule_set_budget_bucket
from acme_data.domains.quality.rule_set.set_score.regional_rule_set_score import RegionalRuleSetScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveExpectationBudgetStatus(StrEnum):
    """Where a adaptive expectation budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveExpectationBudget:
    """A adaptive expectation budget as the expectation team keeps it."""

    code: str
    name: str
    duration_minutes: int
    external_ref: str
    pinned: bool
    summary: str
    active: bool
    region: str
    country: str
    status: AdaptiveExpectationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExpectationBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExpectationBudgetStatus) -> bool:
        match self.status:
            case AdaptiveExpectationBudgetStatus.IDLE:
                match next_:
                    case AdaptiveExpectationBudgetStatus.READY:
                        return True
                return False
            case AdaptiveExpectationBudgetStatus.WARMING:
                return next_ == AdaptiveExpectationBudgetStatus.READY or next_ == AdaptiveExpectationBudgetStatus.DRAINING
            case AdaptiveExpectationBudgetStatus.READY:
                return next_ == AdaptiveExpectationBudgetStatus.DRAINING or next_ == AdaptiveExpectationBudgetStatus.STOPPED
            case AdaptiveExpectationBudgetStatus.DRAINING:
                return next_ == AdaptiveExpectationBudgetStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveExpectationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive expectation budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> AdaptiveExpectationBudget:
        return AdaptiveExpectationBudget(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            pinned=self.pinned,
            summary=self.summary,
            active=self.active,
            region=self.region,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_expectation_budget(code: str, name: str) -> AdaptiveExpectationBudget:
    """Starts a adaptive expectation budget in status idle."""
    return AdaptiveExpectationBudget(
        code=code,
        name=name,
        duration_minutes=0,
        external_ref="",
        pinned=False,
        summary="",
        active=False,
        region="",
        country="",
        status=AdaptiveExpectationBudgetStatus.IDLE,
    )


class AdaptiveExpectationBudgetRule(Protocol):
    """A rule a adaptive expectation budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExpectationBudget) -> list[str]: ...


@dataclass
class AdaptiveExpectationBudgetPinnedGuardRule:
    limit: int

    def check(self, item: AdaptiveExpectationBudget) -> list[str]:
        if item.pinned and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while pinned"]
        return []


@dataclass
class AdaptiveExpectationBudgetNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveExpectationBudget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExpectationBudgetRequiredExternalRefRule:
    message: str

    def check(self, item: AdaptiveExpectationBudget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationBudgetSummaryLengthRule:
    max_length: int

    def check(self, item: AdaptiveExpectationBudget) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExpectationBudgetAllowedCountryRule:
    allowed: list[str]

    def check(self, item: AdaptiveExpectationBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is expired"]
        return []


@dataclass
class AdaptiveExpectationBudgetValidator:
    """Runs every rule of a adaptive expectation budget."""

    rules: list[AdaptiveExpectationBudgetRule]

    def validate(self, item: AdaptiveExpectationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExpectationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExpectationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_expectation_budget_validator() -> AdaptiveExpectationBudgetValidator:
    return AdaptiveExpectationBudgetValidator(
        rules=[AdaptiveExpectationBudgetPinnedGuardRule(limit=16), AdaptiveExpectationBudgetNameLengthRule(max_length=120), AdaptiveExpectationBudgetRequiredExternalRefRule(message="adaptive expectation budget needs an entry"), AdaptiveExpectationBudgetSummaryLengthRule(max_length=3600), AdaptiveExpectationBudgetAllowedCountryRule(allowed=["lenient"])],
    )


class AdaptiveExpectationBudgetStore(Protocol):
    """Keeps adaptive expectation budgets by code."""

    def find(self, code: str) -> AdaptiveExpectationBudget | None: ...

    def save(self, item: AdaptiveExpectationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExpectationBudget]: ...


@dataclass
class MemoryAdaptiveExpectationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExpectationBudget]
    order: list[str]

    def find(self, code: str) -> AdaptiveExpectationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExpectationBudget) -> None:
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

    def list(self) -> list[AdaptiveExpectationBudget]:
        out: list[AdaptiveExpectationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_expectation_budget_store() -> AdaptiveExpectationBudgetStore:
    return MemoryAdaptiveExpectationBudgetStore(items={}, order=[])


@dataclass
class CachedAdaptiveExpectationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExpectationBudgetStore
    entries: dict[str, AdaptiveExpectationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExpectationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExpectationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExpectationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExpectationBudget]:
        return self.inner.list()


def new_cached_adaptive_expectation_budget_store(
    inner: MemoryAdaptiveExpectationBudgetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExpectationBudgetStore:
    return CachedAdaptiveExpectationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExpectationBudgetQuery:
    """Selects adaptive expectation budgets. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExpectationBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExpectationBudget]) -> list[AdaptiveExpectationBudget]:
        matched: list[AdaptiveExpectationBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_expectation_budgets(
    store: AdaptiveExpectationBudgetStore,
    query: AdaptiveExpectationBudgetQuery,
) -> list[AdaptiveExpectationBudget]:
    return query.apply(store.list())


class AdaptiveExpectationBudgetAdjuster(Protocol):
    """One step of the adaptive expectation budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExpectationBudget, value: float) -> float: ...


@dataclass
class TieredAdaptiveExpectationBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExpectationBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveExpectationBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExpectationBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveExpectationBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExpectationBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveExpectationBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExpectationBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExpectationBudgetEngine:
    """Runs the adaptive expectation budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveExpectationBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveExpectationBudget) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExpectationBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_expectation_budget_engine(flags: Registry) -> AdaptiveExpectationBudgetEngine:
    return AdaptiveExpectationBudgetEngine(
        steps=[TieredAdaptiveExpectationBudgetAdjuster(bounds=[1987.0, 3720.0, 6951.0, 9392.0], rates=[1.09, 1.16, 0.88, 0.86]), RoundingAdaptiveExpectationBudgetAdjuster(step=0.5), CapAdaptiveExpectationBudgetAdjuster(cap=38184.0), FlaggedAdaptiveExpectationBudgetAdjuster(flags=flags, flag="adaptive-expectation-budget-weighted", percent=0.2)],
        trace=[],
        floor=4.3,
        ceiling=5468.4,
    )


@dataclass
class AdaptiveExpectationBudgetWorkflow:
    """Moves adaptive expectation budgets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExpectationBudgetStore
    validator: AdaptiveExpectationBudgetValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExpectationBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExpectationBudgetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExpectationBudgetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation budget {code} not found")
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


def new_adaptive_expectation_budget_workflow(
    store: AdaptiveExpectationBudgetStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExpectationBudgetWorkflow:
    return AdaptiveExpectationBudgetWorkflow(
        store=store,
        validator=default_adaptive_expectation_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_expectation_budget_engine(flags),
    )


def merge_adaptive_expectation_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_expectation_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_regional_rule_set_scores_for_budget(items: list[RegionalRuleSetScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_adaptive_expectation_budgets_from_score(
    items: list[RegionalRuleSetScore],
) -> list[AdaptiveExpectationBudget]:
    out: list[AdaptiveExpectationBudget] = []
    for item in items:
        derived = new_adaptive_expectation_budget(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_adaptive_expectation_budget(item: AdaptiveExpectationBudget) -> str:
    return pending_rule_set_budget_bucket(item.measured_value())
