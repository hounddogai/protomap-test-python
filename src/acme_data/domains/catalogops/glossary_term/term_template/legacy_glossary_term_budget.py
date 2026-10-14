"""Legacy glossary term budgets: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_checkpoint.certification_allocation import (
    CertificationAllocation,
)
from acme_data.domains.catalogops.certification.certification_checkpoint.default_certification_checkpoint import (
    default_certification_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyGlossaryTermBudgetStatus(StrEnum):
    """Where a legacy glossary term budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyGlossaryTermBudget:
    """The record of a legacy glossary term budget and its current status."""

    code: str
    label: str
    threshold: float
    pinned: bool
    duration_minutes: int
    partition: str
    status: LegacyGlossaryTermBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGlossaryTermBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyGlossaryTermBudgetStatus) -> bool:
        match self.status:
            case LegacyGlossaryTermBudgetStatus.PLANNED:
                match next_:
                    case LegacyGlossaryTermBudgetStatus.SCHEDULED:
                        return True
                return False
            case LegacyGlossaryTermBudgetStatus.SCHEDULED:
                match next_:
                    case LegacyGlossaryTermBudgetStatus.COMPLETED:
                        return True
                return False
            case LegacyGlossaryTermBudgetStatus.IN_PROGRESS:
                return next_ == LegacyGlossaryTermBudgetStatus.COMPLETED or next_ == LegacyGlossaryTermBudgetStatus.CANCELLED
            case LegacyGlossaryTermBudgetStatus.COMPLETED:
                return next_ == LegacyGlossaryTermBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyGlossaryTermBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy glossary term budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy glossary term budget'} {self.code}"

    def net_value(self) -> float:
        return round(self.threshold - float(self.duration_minutes), 2)

    def copy(self) -> LegacyGlossaryTermBudget:
        return LegacyGlossaryTermBudget(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_glossary_term_budget(code: str, label: str) -> LegacyGlossaryTermBudget:
    """Starts a legacy glossary term budget in status planned."""
    return LegacyGlossaryTermBudget(
        code=code,
        label=label,
        threshold=0.0,
        pinned=False,
        duration_minutes=0,
        partition="",
        status=LegacyGlossaryTermBudgetStatus.PLANNED,
    )


class LegacyGlossaryTermBudgetRule(Protocol):
    """A rule a legacy glossary term budget must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGlossaryTermBudget) -> list[str]: ...


@dataclass
class LegacyGlossaryTermBudgetPartitionLengthRule:
    max_length: int

    def check(self, item: LegacyGlossaryTermBudget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyGlossaryTermBudgetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyGlossaryTermBudget) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LegacyGlossaryTermBudgetRequiredPartitionRule:
    message: str

    def check(self, item: LegacyGlossaryTermBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGlossaryTermBudgetValidator:
    """Runs every rule of a legacy glossary term budget."""

    rules: list[LegacyGlossaryTermBudgetRule]

    def validate(self, item: LegacyGlossaryTermBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyGlossaryTermBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGlossaryTermBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_glossary_term_budget_validator() -> LegacyGlossaryTermBudgetValidator:
    return LegacyGlossaryTermBudgetValidator(
        rules=[LegacyGlossaryTermBudgetPartitionLengthRule(max_length=255), LegacyGlossaryTermBudgetDurationMinutesRangeRule(min=120, max=255), LegacyGlossaryTermBudgetRequiredPartitionRule(message="legacy glossary term budget needs this field")],
    )


class LegacyGlossaryTermBudgetStore(Protocol):
    """Keeps legacy glossary term budgets by code."""

    def find(self, code: str) -> LegacyGlossaryTermBudget | None: ...

    def save(self, item: LegacyGlossaryTermBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyGlossaryTermBudget]: ...


@dataclass
class MemoryLegacyGlossaryTermBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyGlossaryTermBudget]
    order: list[str]

    def find(self, code: str) -> LegacyGlossaryTermBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyGlossaryTermBudget) -> None:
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

    def list(self) -> list[LegacyGlossaryTermBudget]:
        out: list[LegacyGlossaryTermBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_glossary_term_budget_store() -> LegacyGlossaryTermBudgetStore:
    return MemoryLegacyGlossaryTermBudgetStore(items={}, order=[])


@dataclass
class CachedLegacyGlossaryTermBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyGlossaryTermBudgetStore
    entries: dict[str, LegacyGlossaryTermBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyGlossaryTermBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyGlossaryTermBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyGlossaryTermBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyGlossaryTermBudget]:
        return self.inner.list()


def new_cached_legacy_glossary_term_budget_store(
    inner: MemoryLegacyGlossaryTermBudgetStore,
    ttl: int,
    clock: Clock,
) -> LegacyGlossaryTermBudgetStore:
    return CachedLegacyGlossaryTermBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyGlossaryTermBudgetQuery:
    """Selects legacy glossary term budgets. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyGlossaryTermBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyGlossaryTermBudget]) -> list[LegacyGlossaryTermBudget]:
        matched: list[LegacyGlossaryTermBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_glossary_term_budgets(
    store: LegacyGlossaryTermBudgetStore,
    query: LegacyGlossaryTermBudgetQuery,
) -> list[LegacyGlossaryTermBudget]:
    return query.apply(store.list())


class LegacyGlossaryTermBudgetModifier(Protocol):
    """One step of the legacy glossary term budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGlossaryTermBudget, value: float) -> float: ...


@dataclass
class LegacyGlossaryTermBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: LegacyGlossaryTermBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredLegacyGlossaryTermBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGlossaryTermBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLegacyGlossaryTermBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyGlossaryTermBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyGlossaryTermBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGlossaryTermBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyGlossaryTermBudgetEngine:
    """Runs the legacy glossary term budget steps in order and keeps a trace of each."""

    steps: list[LegacyGlossaryTermBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyGlossaryTermBudget) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyGlossaryTermBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_glossary_term_budget_engine(flags: Registry) -> LegacyGlossaryTermBudgetEngine:
    return LegacyGlossaryTermBudgetEngine(
        steps=[LegacyGlossaryTermBudgetThresholdOffsetAdjuster(weight=1.59), TieredLegacyGlossaryTermBudgetAdjuster(bounds=[310.0, 560.0, 5223.0, 6189.0], rates=[1.18, 1.04, 0.99, 1.18]), FlaggedLegacyGlossaryTermBudgetAdjuster(flags=flags, flag="legacy-glossary-term-budget-default", percent=-10.0), PercentLegacyGlossaryTermBudgetAdjuster(percent=24.7)],
        trace=[],
        floor=4.9,
        ceiling=51894.9,
    )


@dataclass
class LegacyGlossaryTermBudgetView:
    """How screens and exports show a legacy glossary term budget."""

    code: str
    label: str
    threshold: str
    pinned: str
    duration_minutes: str
    partition: str
    status_label: str


def to_legacy_glossary_term_budget_view(item: LegacyGlossaryTermBudget) -> LegacyGlossaryTermBudgetView:
    return LegacyGlossaryTermBudgetView(
        code=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        pinned=f"{item.pinned}",
        duration_minutes=str(item.duration_minutes),
        partition=truncate(item.partition, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_glossary_term_budget_views(
    items: list[LegacyGlossaryTermBudget],
) -> list[LegacyGlossaryTermBudgetView]:
    views: list[LegacyGlossaryTermBudgetView] = []
    for item in items:
        views.append(to_legacy_glossary_term_budget_view(item))
    return views


def sum_legacy_glossary_term_budget_view(view: LegacyGlossaryTermBudgetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_threshold + float(parsed_duration_minutes)


@dataclass
class LegacyGlossaryTermBudgetCoordinator:
    """Moves legacy glossary term budgets through their life cycle and keeps a journal of what it did."""

    store: LegacyGlossaryTermBudgetStore
    validator: LegacyGlossaryTermBudgetValidator
    clock: Clock
    journal: list[str]
    engine: LegacyGlossaryTermBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyGlossaryTermBudgetStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyGlossaryTermBudgetStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy glossary term budget {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_glossary_term_budget_coordinator(
    store: LegacyGlossaryTermBudgetStore,
    clock: Clock,
    flags: Registry,
) -> LegacyGlossaryTermBudgetCoordinator:
    return LegacyGlossaryTermBudgetCoordinator(
        store=store,
        validator=default_legacy_glossary_term_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_glossary_term_budget_engine(flags),
    )


def probe_legacy_glossary_term_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-glossary-term-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_glossary_term_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_certification_allocations_for_budget(items: list[CertificationAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_legacy_glossary_term_budgets_from_allocation(
    items: list[CertificationAllocation],
) -> list[LegacyGlossaryTermBudget]:
    out: list[LegacyGlossaryTermBudget] = []
    for item in items:
        derived = new_legacy_glossary_term_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_legacy_glossary_term_budget(item: LegacyGlossaryTermBudget) -> str:
    return default_certification_checkpoint_bucket(item.net_value())
