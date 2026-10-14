"""Regional cache entry policies: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.metric.rolling_dimension_metric import rolling_dimension_metric_weight
from acme_data.domains.semantic.dimension.metric.weighted_dimension_template import WeightedDimensionTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCacheEntryPolicyStatus(StrEnum):
    """Where a regional cache entry policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalCacheEntryPolicy:
    """A regional cache entry policy. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    ends_at: int
    minimum: float
    schema_version: int
    maximum: float
    external_ref: str
    cost: float
    category: str
    limit: int
    status: RegionalCacheEntryPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryPolicyStatus) -> bool:
        match self.status:
            case RegionalCacheEntryPolicyStatus.PLANNED:
                match next_:
                    case RegionalCacheEntryPolicyStatus.COMPLETED:
                        return True
                return False
            case RegionalCacheEntryPolicyStatus.SCHEDULED:
                match next_:
                    case RegionalCacheEntryPolicyStatus.COMPLETED | RegionalCacheEntryPolicyStatus.CANCELLED:
                        return True
                return False
            case RegionalCacheEntryPolicyStatus.IN_PROGRESS:
                match next_:
                    case RegionalCacheEntryPolicyStatus.COMPLETED:
                        return True
                return False
            case RegionalCacheEntryPolicyStatus.COMPLETED:
                match next_:
                    case RegionalCacheEntryPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCacheEntryPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - float(self.created_at), 2)

    def copy(self) -> RegionalCacheEntryPolicy:
        return RegionalCacheEntryPolicy(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            ends_at=self.ends_at,
            minimum=self.minimum,
            schema_version=self.schema_version,
            maximum=self.maximum,
            external_ref=self.external_ref,
            cost=self.cost,
            category=self.category,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_cache_entry_policy(code: str, name: str) -> RegionalCacheEntryPolicy:
    """Starts a regional cache entry policy in status planned."""
    return RegionalCacheEntryPolicy(
        code=code,
        name=name,
        created_at=0,
        ends_at=0,
        minimum=0.0,
        schema_version=0,
        maximum=0.0,
        external_ref="",
        cost=0.0,
        category="",
        limit=0,
        status=RegionalCacheEntryPolicyStatus.PLANNED,
    )


class RegionalCacheEntryPolicyRule(Protocol):
    """A rule a regional cache entry policy must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCacheEntryPolicy) -> list[str]: ...


@dataclass
class RegionalCacheEntryPolicyRequiredCodeRule:
    message: str

    def check(self, item: RegionalCacheEntryPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCacheEntryPolicyCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCacheEntryPolicy) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCacheEntryPolicyExternalRefLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryPolicy) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryPolicySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCacheEntryPolicy) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalCacheEntryPolicyValidator:
    """Runs every rule of a regional cache entry policy."""

    rules: list[RegionalCacheEntryPolicyRule]

    def validate(self, item: RegionalCacheEntryPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCacheEntryPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCacheEntryPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cache_entry_policy_validator() -> RegionalCacheEntryPolicyValidator:
    return RegionalCacheEntryPolicyValidator(
        rules=[RegionalCacheEntryPolicyRequiredCodeRule(message="regional cache entry policy needs an entry"), RegionalCacheEntryPolicyCreatedAtRangeRule(min=16, max=32), RegionalCacheEntryPolicyExternalRefLengthRule(max_length=32), RegionalCacheEntryPolicySchemaVersionRangeRule(min=80, max=255)],
    )


class RegionalCacheEntryPolicyStore(Protocol):
    """Keeps regional cache entry policies by code."""

    def find(self, code: str) -> RegionalCacheEntryPolicy | None: ...

    def save(self, item: RegionalCacheEntryPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCacheEntryPolicy]: ...


@dataclass
class MemoryRegionalCacheEntryPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCacheEntryPolicy]
    order: list[str]

    def find(self, code: str) -> RegionalCacheEntryPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCacheEntryPolicy) -> None:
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

    def list(self) -> list[RegionalCacheEntryPolicy]:
        out: list[RegionalCacheEntryPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cache_entry_policy_store() -> RegionalCacheEntryPolicyStore:
    return MemoryRegionalCacheEntryPolicyStore(items={}, order=[])


@dataclass
class CachedRegionalCacheEntryPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCacheEntryPolicyStore
    entries: dict[str, RegionalCacheEntryPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCacheEntryPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCacheEntryPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCacheEntryPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCacheEntryPolicy]:
        return self.inner.list()


def new_cached_regional_cache_entry_policy_store(
    inner: MemoryRegionalCacheEntryPolicyStore,
    ttl: int,
    clock: Clock,
) -> RegionalCacheEntryPolicyStore:
    return CachedRegionalCacheEntryPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCacheEntryPolicyQuery:
    """Selects regional cache entry policies. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCacheEntryPolicy) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCacheEntryPolicy]) -> list[RegionalCacheEntryPolicy]:
        matched: list[RegionalCacheEntryPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cache_entry_policies(
    store: RegionalCacheEntryPolicyStore,
    query: RegionalCacheEntryPolicyQuery,
) -> list[RegionalCacheEntryPolicy]:
    return query.apply(store.list())


class RegionalCacheEntryPolicyStep(Protocol):
    """One step of the regional cache entry policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCacheEntryPolicy, value: float) -> float: ...


@dataclass
class RoundingRegionalCacheEntryPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCacheEntryPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalCacheEntryPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCacheEntryPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryRegionalCacheEntryPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RegionalCacheEntryPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalCacheEntryPolicyEngine:
    """Runs the regional cache entry policy steps in order and keeps a trace of each."""

    steps: list[RegionalCacheEntryPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCacheEntryPolicy) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCacheEntryPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_cache_entry_policy_engine() -> RegionalCacheEntryPolicyEngine:
    return RegionalCacheEntryPolicyEngine(
        steps=[RoundingRegionalCacheEntryPolicyAdjuster(step=0.1), CapRegionalCacheEntryPolicyAdjuster(cap=16109.0), CategoryRegionalCacheEntryPolicyAdjuster(factors={"west": 1.08, "north": 0.99, "central": 1.24})],
        trace=[],
        floor=2.5,
        ceiling=79468.6,
    )


@dataclass
class RegionalCacheEntryPolicyReport:
    """Totals of regional cache entry policies by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_cache_entry_policy_report(
    title: str,
    items: list[RegionalCacheEntryPolicy],
    clock: Clock,
) -> RegionalCacheEntryPolicyReport:
    groups: dict[str, list[RegionalCacheEntryPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCacheEntryPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return RegionalCacheEntryPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCacheEntryPolicyCoordinator:
    """Moves regional cache entry policies through their life cycle and keeps a journal of what it did."""

    store: RegionalCacheEntryPolicyStore
    validator: RegionalCacheEntryPolicyValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCacheEntryPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCacheEntryPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCacheEntryPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry policy {code} not found")
        result = self.engine.compute(item)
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


def new_regional_cache_entry_policy_coordinator(
    store: RegionalCacheEntryPolicyStore,
    clock: Clock,
) -> RegionalCacheEntryPolicyCoordinator:
    return RegionalCacheEntryPolicyCoordinator(
        store=store,
        validator=default_regional_cache_entry_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cache_entry_policy_engine(),
    )


def normalize_regional_cache_entry_policy_code(code: str) -> str:
    """Puts a regional cache entry policy code in its canonical RCEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCEP-"):
        return clean
    return f"RCEP-{clean.replace(' ', '-')}"


def regional_cache_entry_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6289.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6289.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_dimension_templates_for_policy(items: list[WeightedDimensionTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_regional_cache_entry_policies_from_template(
    items: list[WeightedDimensionTemplate],
) -> list[RegionalCacheEntryPolicy]:
    out: list[RegionalCacheEntryPolicy] = []
    for item in items:
        derived = new_regional_cache_entry_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_regional_cache_entry_policy(item: RegionalCacheEntryPolicy) -> float:
    return rolling_dimension_metric_weight(1, True)
