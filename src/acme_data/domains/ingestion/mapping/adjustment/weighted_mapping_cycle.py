"""Weighted mapping cycles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMappingCycleStatus(StrEnum):
    """Where a weighted mapping cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedMappingCycle:
    """A weighted mapping cycle as the mapping team keeps it."""

    code: str
    title: str
    partition: str
    external_ref: str
    bytes_scanned: int
    cost: float
    discount: float
    notes: str
    category: str
    status: WeightedMappingCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMappingCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedMappingCycleStatus) -> bool:
        match self.status:
            case WeightedMappingCycleStatus.DRAFT:
                match next_:
                    case WeightedMappingCycleStatus.PENDING:
                        return True
                return False
            case WeightedMappingCycleStatus.PENDING:
                return next_ == WeightedMappingCycleStatus.ACTIVE or next_ == WeightedMappingCycleStatus.SUSPENDED
            case WeightedMappingCycleStatus.ACTIVE:
                match next_:
                    case WeightedMappingCycleStatus.SUSPENDED | WeightedMappingCycleStatus.CLOSED:
                        return True
                return False
            case WeightedMappingCycleStatus.SUSPENDED:
                return next_ == WeightedMappingCycleStatus.CLOSED
        return False

    def move_to(self, next_: WeightedMappingCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted mapping cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) * self.cost, 2)

    def copy(self) -> WeightedMappingCycle:
        return WeightedMappingCycle(
            code=self.code,
            title=self.title,
            partition=self.partition,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            cost=self.cost,
            discount=self.discount,
            notes=self.notes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_mapping_cycle(code: str, title: str) -> WeightedMappingCycle:
    """Starts a weighted mapping cycle in status draft."""
    return WeightedMappingCycle(
        code=code,
        title=title,
        partition="",
        external_ref="",
        bytes_scanned=0,
        cost=0.0,
        discount=0.0,
        notes="",
        category="",
        status=WeightedMappingCycleStatus.DRAFT,
    )


class WeightedMappingCycleRule(Protocol):
    """A rule a weighted mapping cycle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMappingCycle) -> list[str]: ...


@dataclass
class WeightedMappingCycleTitleLengthRule:
    max_length: int

    def check(self, item: WeightedMappingCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMappingCycleRequiredExternalRefRule:
    message: str

    def check(self, item: WeightedMappingCycle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMappingCycleExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedMappingCycle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMappingCyclePartitionLengthRule:
    max_length: int

    def check(self, item: WeightedMappingCycle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMappingCycleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedMappingCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedMappingCycleValidator:
    """Runs every rule of a weighted mapping cycle."""

    rules: list[WeightedMappingCycleRule]

    def validate(self, item: WeightedMappingCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedMappingCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMappingCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_mapping_cycle_validator() -> WeightedMappingCycleValidator:
    return WeightedMappingCycleValidator(
        rules=[WeightedMappingCycleTitleLengthRule(max_length=32), WeightedMappingCycleRequiredExternalRefRule(message="weighted mapping cycle needs an entry"), WeightedMappingCycleExternalRefLengthRule(max_length=3600), WeightedMappingCyclePartitionLengthRule(max_length=3600), WeightedMappingCycleCodePrefixRule(prefix="OPS")],
    )


class WeightedMappingCycleStore(Protocol):
    """Keeps weighted mapping cycles by code."""

    def find(self, code: str) -> WeightedMappingCycle | None: ...

    def save(self, item: WeightedMappingCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMappingCycle]: ...


@dataclass
class MemoryWeightedMappingCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMappingCycle]
    order: list[str]

    def find(self, code: str) -> WeightedMappingCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMappingCycle) -> None:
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

    def list(self) -> list[WeightedMappingCycle]:
        out: list[WeightedMappingCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_mapping_cycle_store() -> WeightedMappingCycleStore:
    return MemoryWeightedMappingCycleStore(items={}, order=[])


@dataclass
class CachedWeightedMappingCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMappingCycleStore
    entries: dict[str, WeightedMappingCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMappingCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMappingCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMappingCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMappingCycle]:
        return self.inner.list()


def new_cached_weighted_mapping_cycle_store(
    inner: MemoryWeightedMappingCycleStore,
    ttl: int,
    clock: Clock,
) -> WeightedMappingCycleStore:
    return CachedWeightedMappingCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMappingCycleQuery:
    """Selects weighted mapping cycles. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMappingCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMappingCycle]) -> list[WeightedMappingCycle]:
        matched: list[WeightedMappingCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_mapping_cycles(
    store: WeightedMappingCycleStore,
    query: WeightedMappingCycleQuery,
) -> list[WeightedMappingCycle]:
    return query.apply(store.list())


@dataclass
class WeightedMappingCycleView:
    """How screens and exports show a weighted mapping cycle."""

    code_text: str
    title_text: str
    partition_text: str
    external_ref_text: str
    bytes_scanned: str
    cost: str
    discount: str
    notes: str
    category: str
    status_label: str


def to_weighted_mapping_cycle_view(item: WeightedMappingCycle) -> WeightedMappingCycleView:
    return WeightedMappingCycleView(
        code_text=item.code,
        title_text=item.title,
        partition_text=truncate(item.partition, 80),
        external_ref_text=truncate(item.external_ref, 120),
        bytes_scanned=str(item.bytes_scanned),
        cost=format(item.cost, ".2f"),
        discount=format(item.discount, ".2f"),
        notes=truncate(item.notes, 80),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_mapping_cycle_views(items: list[WeightedMappingCycle]) -> list[WeightedMappingCycleView]:
    views: list[WeightedMappingCycleView] = []
    for item in items:
        views.append(to_weighted_mapping_cycle_view(item))
    return views


def sum_weighted_mapping_cycle_view(view: WeightedMappingCycleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_cost = float(view.cost)
    parsed_discount = float(view.discount)
    return float(parsed_bytes_scanned) + parsed_cost + parsed_discount


@dataclass
class WeightedMappingCycleReport:
    """Totals of weighted mapping cycles by category."""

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


def build_weighted_mapping_cycle_report(
    title: str,
    items: list[WeightedMappingCycle],
    clock: Clock,
) -> WeightedMappingCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedMappingCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_mapping_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49712.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49712.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_mapping_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-mapping-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_mapping_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
