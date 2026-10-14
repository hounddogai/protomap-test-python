"""Global expectation overrides: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.ledger.expectation_entry import expectation_entry_bucket
from acme_data.domains.quality.expectation.ledger.expectation_ledger import ExpectationLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalExpectationOverrideStatus(StrEnum):
    """Where a global expectation override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalExpectationOverride:
    """A global expectation override as the expectation team keeps it."""

    code: str
    label: str
    drift: float
    notes: str
    budget: float
    status: GlobalExpectationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExpectationOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalExpectationOverrideStatus) -> bool:
        match self.status:
            case GlobalExpectationOverrideStatus.PROPOSED:
                match next_:
                    case GlobalExpectationOverrideStatus.REJECTED:
                        return True
                return False
            case GlobalExpectationOverrideStatus.APPROVED:
                match next_:
                    case GlobalExpectationOverrideStatus.REJECTED:
                        return True
                return False
            case GlobalExpectationOverrideStatus.REJECTED:
                return next_ == GlobalExpectationOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalExpectationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global expectation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(self.drift + self.budget, 2)

    def copy(self) -> GlobalExpectationOverride:
        return GlobalExpectationOverride(
            code=self.code,
            label=self.label,
            drift=self.drift,
            notes=self.notes,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_expectation_override(code: str, label: str) -> GlobalExpectationOverride:
    """Starts a global expectation override in status proposed."""
    return GlobalExpectationOverride(
        code=code,
        label=label,
        drift=0.0,
        notes="",
        budget=0.0,
        status=GlobalExpectationOverrideStatus.PROPOSED,
    )


class GlobalExpectationOverrideRule(Protocol):
    """A rule a global expectation override must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExpectationOverride) -> list[str]: ...


@dataclass
class GlobalExpectationOverrideRequiredLabelRule:
    message: str

    def check(self, item: GlobalExpectationOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExpectationOverrideBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExpectationOverride) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExpectationOverrideNotesLengthRule:
    max_length: int

    def check(self, item: GlobalExpectationOverride) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExpectationOverrideValidator:
    """Runs every rule of a global expectation override."""

    rules: list[GlobalExpectationOverrideRule]

    def validate(self, item: GlobalExpectationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExpectationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExpectationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_expectation_override_validator() -> GlobalExpectationOverrideValidator:
    return GlobalExpectationOverrideValidator(
        rules=[GlobalExpectationOverrideRequiredLabelRule(message="global expectation override needs this field"), GlobalExpectationOverrideBudgetRangeRule(min=7.2, max=248.4), GlobalExpectationOverrideNotesLengthRule(max_length=1000)],
    )


class GlobalExpectationOverrideStore(Protocol):
    """Keeps global expectation overrides by code."""

    def find(self, code: str) -> GlobalExpectationOverride | None: ...

    def save(self, item: GlobalExpectationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExpectationOverride]: ...


@dataclass
class MemoryGlobalExpectationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExpectationOverride]
    order: list[str]

    def find(self, code: str) -> GlobalExpectationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExpectationOverride) -> None:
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

    def list(self) -> list[GlobalExpectationOverride]:
        out: list[GlobalExpectationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_expectation_override_store() -> GlobalExpectationOverrideStore:
    return MemoryGlobalExpectationOverrideStore(items={}, order=[])


@dataclass
class CachedGlobalExpectationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExpectationOverrideStore
    entries: dict[str, GlobalExpectationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExpectationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExpectationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExpectationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExpectationOverride]:
        return self.inner.list()


def new_cached_global_expectation_override_store(
    inner: MemoryGlobalExpectationOverrideStore,
    ttl: int,
    clock: Clock,
) -> GlobalExpectationOverrideStore:
    return CachedGlobalExpectationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExpectationOverrideQuery:
    """Selects global expectation overrides. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExpectationOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExpectationOverride]) -> list[GlobalExpectationOverride]:
        matched: list[GlobalExpectationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_expectation_overrides(
    store: GlobalExpectationOverrideStore,
    query: GlobalExpectationOverrideQuery,
) -> list[GlobalExpectationOverride]:
    return query.apply(store.list())


class GlobalExpectationOverrideModifier(Protocol):
    """One step of the global expectation override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExpectationOverride, value: float) -> float: ...


@dataclass
class RoundingGlobalExpectationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalExpectationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalExpectationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExpectationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelGlobalExpectationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalExpectationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalExpectationOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExpectationOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalExpectationOverrideEngine:
    """Runs the global expectation override steps in order and keeps a trace of each."""

    steps: list[GlobalExpectationOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalExpectationOverride) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[GlobalExpectationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_expectation_override_engine() -> GlobalExpectationOverrideEngine:
    return GlobalExpectationOverrideEngine(
        steps=[RoundingGlobalExpectationOverrideAdjuster(step=0.05), CapGlobalExpectationOverrideAdjuster(cap=46423.0), LabelGlobalExpectationOverrideAdjuster(factors={"online": 1.09, "central": 1.23, "west": 0.71}), TieredGlobalExpectationOverrideAdjuster(bounds=[3890.0, 7800.0, 9038.0], rates=[0.93, 0.99, 1.02])],
        trace=[],
        floor=0.2,
        ceiling=71853.2,
    )


@dataclass
class GlobalExpectationOverrideWorkflow:
    """Moves global expectation overrides through their life cycle and keeps a journal of what it did."""

    store: GlobalExpectationOverrideStore
    validator: GlobalExpectationOverrideValidator
    clock: Clock
    journal: list[str]
    engine: GlobalExpectationOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation override {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExpectationOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExpectationOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global expectation override {code} not found")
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


def new_global_expectation_override_workflow(
    store: GlobalExpectationOverrideStore,
    clock: Clock,
) -> GlobalExpectationOverrideWorkflow:
    return GlobalExpectationOverrideWorkflow(
        store=store,
        validator=default_global_expectation_override_validator(),
        clock=clock,
        journal=[],
        engine=default_global_expectation_override_engine(),
    )


def global_expectation_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_global_expectation_override_code(code: str) -> str:
    """Puts a global expectation override code in its canonical GEO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEO-"):
        return clean
    return f"GEO-{clean.replace(' ', '-')}"


def global_expectation_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_expectation_ledgers_for_override(items: list[ExpectationLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_expectation_overrides_from_ledger(
    items: list[ExpectationLedger],
) -> list[GlobalExpectationOverride]:
    out: list[GlobalExpectationOverride] = []
    for item in items:
        derived = new_global_expectation_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_global_expectation_override(item: GlobalExpectationOverride) -> str:
    return expectation_entry_bucket(item.adjusted_exposure())
