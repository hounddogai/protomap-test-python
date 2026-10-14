"""Cache entry policies: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryPolicyStatus(StrEnum):
    """Where a cache entry policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryPolicy:
    """A cache entry policy. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    amount: float
    partition: str
    pinned: bool
    checksum: str
    column: str
    status: CacheEntryPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryPolicyStatus) -> bool:
        match self.status:
            case CacheEntryPolicyStatus.PLANNED:
                match next_:
                    case CacheEntryPolicyStatus.IN_PROGRESS | CacheEntryPolicyStatus.CANCELLED:
                        return True
                return False
            case CacheEntryPolicyStatus.SCHEDULED:
                return next_ == CacheEntryPolicyStatus.IN_PROGRESS or next_ == CacheEntryPolicyStatus.CANCELLED
            case CacheEntryPolicyStatus.IN_PROGRESS:
                return next_ == CacheEntryPolicyStatus.CANCELLED
            case CacheEntryPolicyStatus.COMPLETED:
                match next_:
                    case CacheEntryPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CacheEntryPolicy:
        return CacheEntryPolicy(
            code=self.code,
            title=self.title,
            country=self.country,
            amount=self.amount,
            partition=self.partition,
            pinned=self.pinned,
            checksum=self.checksum,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_policy(code: str, title: str) -> CacheEntryPolicy:
    """Starts a cache entry policy in status planned."""
    return CacheEntryPolicy(
        code=code,
        title=title,
        country="",
        amount=0.0,
        partition="",
        pinned=False,
        checksum="",
        column="",
        status=CacheEntryPolicyStatus.PLANNED,
    )


class CacheEntryPolicyRule(Protocol):
    """A rule a cache entry policy must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryPolicy) -> list[str]: ...


@dataclass
class CacheEntryPolicyPinnedGuardRule:
    limit: float

    def check(self, item: CacheEntryPolicy) -> list[str]:
        if item.pinned and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CacheEntryPolicyTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntryPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryPolicyCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryPolicyRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryPolicyValidator:
    """Runs every rule of a cache entry policy."""

    rules: list[CacheEntryPolicyRule]

    def validate(self, item: CacheEntryPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_policy_validator() -> CacheEntryPolicyValidator:
    return CacheEntryPolicyValidator(
        rules=[CacheEntryPolicyPinnedGuardRule(limit=2.4), CacheEntryPolicyTitleLengthRule(max_length=1000), CacheEntryPolicyCodePrefixRule(prefix="REF"), CacheEntryPolicyRequiredTitleRule(message="cache entry policy needs a value")],
    )


class CacheEntryPolicyStore(Protocol):
    """Keeps cache entry policies by code."""

    def find(self, code: str) -> CacheEntryPolicy | None: ...

    def save(self, item: CacheEntryPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryPolicy]: ...


@dataclass
class MemoryCacheEntryPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryPolicy]
    order: list[str]

    def find(self, code: str) -> CacheEntryPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryPolicy) -> None:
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

    def list(self) -> list[CacheEntryPolicy]:
        out: list[CacheEntryPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_policy_store() -> CacheEntryPolicyStore:
    return MemoryCacheEntryPolicyStore(items={}, order=[])


@dataclass
class CachedCacheEntryPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryPolicyStore
    entries: dict[str, CacheEntryPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryPolicy]:
        return self.inner.list()


def new_cached_cache_entry_policy_store(
    inner: MemoryCacheEntryPolicyStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryPolicyStore:
    return CachedCacheEntryPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryPolicyQuery:
    """Selects cache entry policies. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryPolicy]) -> list[CacheEntryPolicy]:
        matched: list[CacheEntryPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_policies(store: CacheEntryPolicyStore, query: CacheEntryPolicyQuery) -> list[CacheEntryPolicy]:
    return query.apply(store.list())


class CacheEntryPolicyAdjuster(Protocol):
    """One step of the cache entry policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryPolicy, value: float) -> float: ...


@dataclass
class CacheEntryPolicyAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CacheEntryPolicy, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumCacheEntryPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCacheEntryPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryCacheEntryPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CacheEntryPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryPolicyEngine:
    """Runs the cache entry policy steps in order and keeps a trace of each."""

    steps: list[CacheEntryPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryPolicy) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_policy_engine() -> CacheEntryPolicyEngine:
    return CacheEntryPolicyEngine(
        steps=[CacheEntryPolicyAmountOffsetAdjuster(weight=1.83), MinimumCacheEntryPolicyAdjuster(minimum=45.1), TieredCacheEntryPolicyAdjuster(bounds=[2462.0, 4032.0], rates=[1.09, 1.09]), CountryCacheEntryPolicyAdjuster(factors={"central": 0.8, "retail": 1.12, "north": 0.75})],
        trace=[],
        floor=0.8,
        ceiling=81417.3,
    )


@dataclass
class CacheEntryPolicyView:
    """How screens and exports show a cache entry policy."""

    code_text: str
    title: str
    country: str
    amount: str
    partition: str
    pinned: str
    checksum_text: str
    column: str
    status_label: str


def to_cache_entry_policy_view(item: CacheEntryPolicy) -> CacheEntryPolicyView:
    return CacheEntryPolicyView(
        code_text=item.code,
        title=item.title,
        country=item.country,
        amount=format(item.amount, ".2f"),
        partition=item.partition,
        pinned=f"{item.pinned}",
        checksum_text=truncate(item.checksum, 120),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_policy_views(items: list[CacheEntryPolicy]) -> list[CacheEntryPolicyView]:
    views: list[CacheEntryPolicyView] = []
    for item in items:
        views.append(to_cache_entry_policy_view(item))
    return views


def sum_cache_entry_policy_view(view: CacheEntryPolicyView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class CacheEntryPolicyReport:
    """Totals of cache entry policies by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_cache_entry_policy_report(
    title: str,
    items: list[CacheEntryPolicy],
    clock: Clock,
) -> CacheEntryPolicyReport:
    groups: dict[str, list[CacheEntryPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryPolicyWorkflow:
    """Moves cache entry policies through their life cycle and keeps a journal of what it did."""

    store: CacheEntryPolicyStore
    validator: CacheEntryPolicyValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryPolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryPolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry policy {code} not found")
        result = self.engine.compute(item)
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


def new_cache_entry_policy_workflow(store: CacheEntryPolicyStore, clock: Clock) -> CacheEntryPolicyWorkflow:
    return CacheEntryPolicyWorkflow(
        store=store,
        validator=default_cache_entry_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_policy_engine(),
    )


def cache_entry_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 782.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 782.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cache_entry_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
