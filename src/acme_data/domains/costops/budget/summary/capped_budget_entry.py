"""Capped budget entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedBudgetEntryStatus(StrEnum):
    """Where a capped budget entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedBudgetEntry:
    """One capped budget entry, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    freshness_hours: int
    approved: bool
    partition: str
    capacity: int
    threshold: float
    attributes: dict[str, str]
    currency: str
    status: CappedBudgetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetEntryStatus) -> bool:
        match self.status:
            case CappedBudgetEntryStatus.PLANNED:
                return next_ == CappedBudgetEntryStatus.IN_PROGRESS
            case CappedBudgetEntryStatus.SCHEDULED:
                match next_:
                    case CappedBudgetEntryStatus.CANCELLED:
                        return True
                return False
            case CappedBudgetEntryStatus.IN_PROGRESS:
                return next_ == CappedBudgetEntryStatus.COMPLETED or next_ == CappedBudgetEntryStatus.CANCELLED
            case CappedBudgetEntryStatus.COMPLETED:
                match next_:
                    case CappedBudgetEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedBudgetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.quantity) - float(self.freshness_hours), 2)

    def copy(self) -> CappedBudgetEntry:
        return CappedBudgetEntry(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            partition=self.partition,
            capacity=self.capacity,
            threshold=self.threshold,
            attributes=self.attributes,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_budget_entry(code: str, label: str) -> CappedBudgetEntry:
    """Starts a capped budget entry in status planned."""
    return CappedBudgetEntry(
        code=code,
        label=label,
        quantity=0,
        freshness_hours=0,
        approved=False,
        partition="",
        capacity=0,
        threshold=0.0,
        attributes={},
        currency="",
        status=CappedBudgetEntryStatus.PLANNED,
    )


class CappedBudgetEntryRule(Protocol):
    """A rule a capped budget entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedBudgetEntry) -> list[str]: ...


@dataclass
class CappedBudgetEntryRequiredPartitionRule:
    message: str

    def check(self, item: CappedBudgetEntry) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBudgetEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedBudgetEntry) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedBudgetEntryRequiredCodeRule:
    message: str

    def check(self, item: CappedBudgetEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBudgetEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedBudgetEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class CappedBudgetEntryFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CappedBudgetEntry) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class CappedBudgetEntryValidator:
    """Runs every rule of a capped budget entry."""

    rules: list[CappedBudgetEntryRule]

    def validate(self, item: CappedBudgetEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedBudgetEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBudgetEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_budget_entry_validator() -> CappedBudgetEntryValidator:
    return CappedBudgetEntryValidator(
        rules=[CappedBudgetEntryRequiredPartitionRule(message="capped budget entry needs a value"), CappedBudgetEntryCapacityRangeRule(min=64, max=86400), CappedBudgetEntryRequiredCodeRule(message="capped budget entry needs an entry"), CappedBudgetEntryAllowedCodeRule(allowed=[]), CappedBudgetEntryFreshnessHoursRangeRule(min=255, max=3600)],
    )


class CappedBudgetEntryStore(Protocol):
    """Keeps capped budget entries by code."""

    def find(self, code: str) -> CappedBudgetEntry | None: ...

    def save(self, item: CappedBudgetEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetEntry]: ...


@dataclass
class MemoryCappedBudgetEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetEntry]
    order: list[str]

    def find(self, code: str) -> CappedBudgetEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetEntry) -> None:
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

    def list(self) -> list[CappedBudgetEntry]:
        out: list[CappedBudgetEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_entry_store() -> CappedBudgetEntryStore:
    return MemoryCappedBudgetEntryStore(items={}, order=[])


@dataclass
class CachedCappedBudgetEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetEntryStore
    entries: dict[str, CappedBudgetEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetEntry]:
        return self.inner.list()


def new_cached_capped_budget_entry_store(
    inner: MemoryCappedBudgetEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetEntryStore:
    return CachedCappedBudgetEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedBudgetEntryQuery:
    """Selects capped budget entries. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetEntry]) -> list[CappedBudgetEntry]:
        matched: list[CappedBudgetEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_entries(
    store: CappedBudgetEntryStore,
    query: CappedBudgetEntryQuery,
) -> list[CappedBudgetEntry]:
    return query.apply(store.list())


class CappedBudgetEntryStep(Protocol):
    """One step of the capped budget entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBudgetEntry, value: float) -> float: ...


@dataclass
class CappedBudgetEntryThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: CappedBudgetEntry, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentCappedBudgetEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedBudgetEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedBudgetEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBudgetEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelCappedBudgetEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedBudgetEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedBudgetEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedBudgetEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedBudgetEntryEngine:
    """Runs the capped budget entry steps in order and keeps a trace of each."""

    steps: list[CappedBudgetEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedBudgetEntry) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedBudgetEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_budget_entry_engine() -> CappedBudgetEntryEngine:
    return CappedBudgetEntryEngine(
        steps=[CappedBudgetEntryThresholdOffsetAdjuster(weight=0.24), PercentCappedBudgetEntryAdjuster(percent=2.9), TieredCappedBudgetEntryAdjuster(bounds=[1123.0, 8483.0, 9063.0], rates=[0.9, 0.86, 1.08]), LabelCappedBudgetEntryAdjuster(factors={"online": 1.05, "east": 1.03}), MinimumCappedBudgetEntryAdjuster(minimum=27.7)],
        trace=[],
        floor=2.2,
        ceiling=36633.8,
    )


@dataclass
class CappedBudgetEntryView:
    """How screens and exports show a capped budget entry."""

    code: str
    label: str
    quantity: str
    freshness_hours: str
    approved_text: str
    partition: str
    capacity_text: str
    threshold_text: str
    currency: str
    status_label: str


def to_capped_budget_entry_view(item: CappedBudgetEntry) -> CappedBudgetEntryView:
    return CappedBudgetEntryView(
        code=truncate(item.code, 64),
        label=item.label,
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        approved_text=f"{item.approved}",
        partition=item.partition,
        capacity_text=str(item.capacity),
        threshold_text=format(item.threshold, ".2f"),
        currency=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_budget_entry_views(items: list[CappedBudgetEntry]) -> list[CappedBudgetEntryView]:
    views: list[CappedBudgetEntryView] = []
    for item in items:
        views.append(to_capped_budget_entry_view(item))
    return views


def sum_capped_budget_entry_view(view: CappedBudgetEntryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_quantity) + float(parsed_freshness_hours) + float(parsed_capacity)


@dataclass
class CappedBudgetEntryManager:
    """Moves capped budget entries through their life cycle and keeps a journal of what it did."""

    store: CappedBudgetEntryStore
    validator: CappedBudgetEntryValidator
    clock: Clock
    journal: list[str]
    engine: CappedBudgetEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedBudgetEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedBudgetEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped budget entry {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_budget_entry_manager(store: CappedBudgetEntryStore, clock: Clock) -> CappedBudgetEntryManager:
    return CappedBudgetEntryManager(
        store=store,
        validator=default_capped_budget_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_budget_entry_engine(),
    )


def probe_capped_budget_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-budget-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_budget_entry(score: float) -> str:
    """Names the band a capped budget entry score falls in."""
    if score < 19.7:
        return "high"
    if score < 33.5:
        return "elevated"
    if score < 90.8:
        return "medium"
    return "minimal"


def capped_budget_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33869.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33869.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_capped_budget_entry_code(code: str) -> str:
    """Puts a capped budget entry code in its canonical CBE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBE-"):
        return clean
    return f"CBE-{clean.replace(' ', '-')}"
