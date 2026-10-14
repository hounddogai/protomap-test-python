"""Storage tier ledgers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierLedgerStatus(StrEnum):
    """Where a storage tier ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierLedger:
    """One storage tier ledger, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    category: str
    window_days: int
    status: StorageTierLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierLedgerStatus) -> bool:
        match self.status:
            case StorageTierLedgerStatus.CREATED:
                return next_ == StorageTierLedgerStatus.VALIDATED
            case StorageTierLedgerStatus.VALIDATED:
                return next_ == StorageTierLedgerStatus.RETIRED
            case StorageTierLedgerStatus.PUBLISHED:
                match next_:
                    case StorageTierLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(self.cost - float(self.window_days), 2)

    def copy(self) -> StorageTierLedger:
        return StorageTierLedger(
            code=self.code,
            label=self.label,
            cost=self.cost,
            category=self.category,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_storage_tier_ledger(code: str, label: str) -> StorageTierLedger:
    """Starts a storage tier ledger in status created."""
    return StorageTierLedger(
        code=code,
        label=label,
        cost=0.0,
        category="",
        window_days=0,
        status=StorageTierLedgerStatus.CREATED,
    )


class StorageTierLedgerRule(Protocol):
    """A rule a storage tier ledger must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierLedger) -> list[str]: ...


@dataclass
class StorageTierLedgerAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: StorageTierLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is missing"]
        return []


@dataclass
class StorageTierLedgerCostRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierLedger) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierLedgerCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierLedgerCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierLedgerLabelLengthRule:
    max_length: int

    def check(self, item: StorageTierLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierLedgerValidator:
    """Runs every rule of a storage tier ledger."""

    rules: list[StorageTierLedgerRule]

    def validate(self, item: StorageTierLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_ledger_validator() -> StorageTierLedgerValidator:
    return StorageTierLedgerValidator(
        rules=[StorageTierLedgerAllowedCategoryRule(allowed=[]), StorageTierLedgerCostRangeRule(min=6.4, max=181.2), StorageTierLedgerCodeLengthRule(max_length=255), StorageTierLedgerCodePrefixRule(prefix="ACM"), StorageTierLedgerLabelLengthRule(max_length=32)],
    )


class StorageTierLedgerStore(Protocol):
    """Keeps storage tier ledgers by code."""

    def find(self, code: str) -> StorageTierLedger | None: ...

    def save(self, item: StorageTierLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierLedger]: ...


@dataclass
class MemoryStorageTierLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierLedger]
    order: list[str]

    def find(self, code: str) -> StorageTierLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierLedger) -> None:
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

    def list(self) -> list[StorageTierLedger]:
        out: list[StorageTierLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_ledger_store() -> StorageTierLedgerStore:
    return MemoryStorageTierLedgerStore(items={}, order=[])


@dataclass
class CachedStorageTierLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierLedgerStore
    entries: dict[str, StorageTierLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierLedger]:
        return self.inner.list()


def new_cached_storage_tier_ledger_store(
    inner: MemoryStorageTierLedgerStore,
    ttl: int,
    clock: Clock,
) -> StorageTierLedgerStore:
    return CachedStorageTierLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierLedgerQuery:
    """Selects storage tier ledgers. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierLedger]) -> list[StorageTierLedger]:
        matched: list[StorageTierLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_ledgers(
    store: StorageTierLedgerStore,
    query: StorageTierLedgerQuery,
) -> list[StorageTierLedger]:
    return query.apply(store.list())


class StorageTierLedgerModifier(Protocol):
    """One step of the storage tier ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierLedger, value: float) -> float: ...


@dataclass
class MinimumStorageTierLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryStorageTierLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StorageTierLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStorageTierLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierLedgerCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: StorageTierLedger, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapStorageTierLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierLedgerEngine:
    """Runs the storage tier ledger steps in order and keeps a trace of each."""

    steps: list[StorageTierLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierLedger) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_ledger_engine() -> StorageTierLedgerEngine:
    return StorageTierLedgerEngine(
        steps=[MinimumStorageTierLedgerAdjuster(minimum=26.3), CategoryStorageTierLedgerAdjuster(factors={"east": 0.96, "north": 0.81}), PercentStorageTierLedgerAdjuster(percent=-19.2), StorageTierLedgerCostOffsetAdjuster(weight=0.62), CapStorageTierLedgerAdjuster(cap=43130.0)],
        trace=[],
        floor=3.2,
        ceiling=22256.8,
    )


@dataclass
class StorageTierLedgerView:
    """How screens and exports show a storage tier ledger."""

    code: str
    label_text: str
    cost: str
    category: str
    window_days: str
    status_label: str


def to_storage_tier_ledger_view(item: StorageTierLedger) -> StorageTierLedgerView:
    return StorageTierLedgerView(
        code=item.code,
        label_text=item.label,
        cost=format(item.cost, ".2f"),
        category=truncate(item.category, 40),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_ledger_views(items: list[StorageTierLedger]) -> list[StorageTierLedgerView]:
    views: list[StorageTierLedgerView] = []
    for item in items:
        views.append(to_storage_tier_ledger_view(item))
    return views


def sum_storage_tier_ledger_view(view: StorageTierLedgerView) -> float:
    parsed_cost = float(view.cost)
    parsed_window_days = int(view.window_days)
    return parsed_cost + float(parsed_window_days)


@dataclass
class StorageTierLedgerReport:
    """Totals of storage tier ledgers by category."""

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


def build_storage_tier_ledger_report(
    title: str,
    items: list[StorageTierLedger],
    clock: Clock,
) -> StorageTierLedgerReport:
    groups: dict[str, list[StorageTierLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StorageTierLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierLedgerDesk:
    """Moves storage tier ledgers through their life cycle and keeps a journal of what it did."""

    store: StorageTierLedgerStore
    validator: StorageTierLedgerValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier ledger {code} not found")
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


def new_storage_tier_ledger_desk(store: StorageTierLedgerStore, clock: Clock) -> StorageTierLedgerDesk:
    return StorageTierLedgerDesk(
        store=store,
        validator=default_storage_tier_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_ledger_engine(),
    )


def normalize_storage_tier_ledger_code(code: str) -> str:
    """Puts a storage tier ledger code in its canonical STL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STL-"):
        return clean
    return f"STL-{clean.replace(' ', '-')}"


def merge_storage_tier_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_storage_tier_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
