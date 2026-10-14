"""Mapping allocations: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_ledger.fallback_connector_summary import (
    normalize_fallback_connector_summary_code,
)
from acme_data.domains.ingestion.connector.connector_ledger.primary_connector_ledger import PrimaryConnectorLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingAllocationStatus(StrEnum):
    """Where a mapping allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingAllocation:
    """A mapping allocation as the mapping team keeps it."""

    code: str
    name: str
    ends_at: int
    segment: str
    phone: str
    threshold: float
    status: MappingAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingAllocationStatus) -> bool:
        match self.status:
            case MappingAllocationStatus.PROPOSED:
                return next_ == MappingAllocationStatus.REJECTED or next_ == MappingAllocationStatus.WITHDRAWN
            case MappingAllocationStatus.APPROVED:
                return next_ == MappingAllocationStatus.WITHDRAWN
            case MappingAllocationStatus.REJECTED:
                return next_ == MappingAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: MappingAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'mapping allocation'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.ends_at) - self.threshold, 2)

    def copy(self) -> MappingAllocation:
        return MappingAllocation(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            segment=self.segment,
            phone=self.phone,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_mapping_allocation(code: str, name: str) -> MappingAllocation:
    """Starts a mapping allocation in status proposed."""
    return MappingAllocation(
        code=code,
        name=name,
        ends_at=0,
        segment="",
        phone="",
        threshold=0.0,
        status=MappingAllocationStatus.PROPOSED,
    )


class MappingAllocationRule(Protocol):
    """A rule a mapping allocation must pass. Check returns its problems, or none."""

    def check(self, item: MappingAllocation) -> list[str]: ...


@dataclass
class MappingAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: MappingAllocation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class MappingAllocationRequiredNameRule:
    message: str

    def check(self, item: MappingAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingAllocationCodeLengthRule:
    max_length: int

    def check(self, item: MappingAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingAllocationValidator:
    """Runs every rule of a mapping allocation."""

    rules: list[MappingAllocationRule]

    def validate(self, item: MappingAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_allocation_validator() -> MappingAllocationValidator:
    return MappingAllocationValidator(
        rules=[MappingAllocationEndsAtRangeRule(min=1000, max=86400), MappingAllocationRequiredNameRule(message="mapping allocation needs an entry"), MappingAllocationCodeLengthRule(max_length=16)],
    )


class MappingAllocationStore(Protocol):
    """Keeps mapping allocations by code."""

    def find(self, code: str) -> MappingAllocation | None: ...

    def save(self, item: MappingAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingAllocation]: ...


@dataclass
class MemoryMappingAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingAllocation]
    order: list[str]

    def find(self, code: str) -> MappingAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingAllocation) -> None:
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

    def list(self) -> list[MappingAllocation]:
        out: list[MappingAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_allocation_store() -> MappingAllocationStore:
    return MemoryMappingAllocationStore(items={}, order=[])


@dataclass
class CachedMappingAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingAllocationStore
    entries: dict[str, MappingAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingAllocation]:
        return self.inner.list()


def new_cached_mapping_allocation_store(
    inner: MemoryMappingAllocationStore,
    ttl: int,
    clock: Clock,
) -> MappingAllocationStore:
    return CachedMappingAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingAllocationQuery:
    """Selects mapping allocations. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingAllocation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingAllocation]) -> list[MappingAllocation]:
        matched: list[MappingAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_allocations(
    store: MappingAllocationStore,
    query: MappingAllocationQuery,
) -> list[MappingAllocation]:
    return query.apply(store.list())


class MappingAllocationAdjuster(Protocol):
    """One step of the mapping allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingAllocation, value: float) -> float: ...


@dataclass
class FlaggedMappingAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMappingAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMappingAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMappingAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MappingAllocationEngine:
    """Runs the mapping allocation steps in order and keeps a trace of each."""

    steps: list[MappingAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingAllocation) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[MappingAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_allocation_engine(flags: Registry) -> MappingAllocationEngine:
    return MappingAllocationEngine(
        steps=[FlaggedMappingAllocationAdjuster(flags=flags, flag="mapping-allocation-capped", percent=-3.4), RoundingMappingAllocationAdjuster(step=0.05), PercentMappingAllocationAdjuster(percent=-22.2), MinimumMappingAllocationAdjuster(minimum=11.8)],
        trace=[],
        floor=3.6,
        ceiling=88691.1,
    )


@dataclass
class MappingAllocationView:
    """How screens and exports show a mapping allocation."""

    code_text: str
    name: str
    ends_at_text: str
    segment: str
    phone_text: str
    threshold: str
    status_label: str


def to_mapping_allocation_view(item: MappingAllocation) -> MappingAllocationView:
    return MappingAllocationView(
        code_text=item.code,
        name=item.name,
        ends_at_text=str(item.ends_at),
        segment=item.segment,
        phone_text=item.phone,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_mapping_allocation_views(items: list[MappingAllocation]) -> list[MappingAllocationView]:
    views: list[MappingAllocationView] = []
    for item in items:
        views.append(to_mapping_allocation_view(item))
    return views


def sum_mapping_allocation_view(view: MappingAllocationView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_ends_at) + parsed_threshold


@dataclass
class MappingAllocationReport:
    """Totals of mapping allocations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_mapping_allocation_report(
    title: str,
    items: list[MappingAllocation],
    clock: Clock,
) -> MappingAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return MappingAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingAllocationCoordinator:
    """Moves mapping allocations through their life cycle and keeps a journal of what it did."""

    store: MappingAllocationStore
    validator: MappingAllocationValidator
    clock: Clock
    journal: list[str]
    engine: MappingAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_allocation_coordinator(
    store: MappingAllocationStore,
    clock: Clock,
    flags: Registry,
) -> MappingAllocationCoordinator:
    return MappingAllocationCoordinator(
        store=store,
        validator=default_mapping_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_allocation_engine(flags),
    )


def classify_mapping_allocation(score: float) -> str:
    """Names the band a mapping allocation score falls in."""
    if score < 32.1:
        return "elevated"
    if score < 51.6:
        return "ok"
    if score < 65.6:
        return "critical"
    if score < 92.8:
        return "high"
    return "low"


def mapping_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_primary_connector_ledgers_for_allocation(items: list[PrimaryConnectorLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_mapping_allocations_from_ledger(items: list[PrimaryConnectorLedger]) -> list[MappingAllocation]:
    out: list[MappingAllocation] = []
    for item in items:
        derived = new_mapping_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_mapping_allocation(item: MappingAllocation) -> str:
    return normalize_fallback_connector_summary_code(item.code)
