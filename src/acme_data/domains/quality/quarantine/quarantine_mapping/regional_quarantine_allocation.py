"""Regional quarantine allocations: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.tiered_run_checkpoint.default_check_run_notice import DefaultCheckRunNotice
from acme_data.domains.quality.check_run.tiered_run_checkpoint.tiered_check_run_checkpoint import (
    tiered_check_run_checkpoint_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RegionalQuarantineAllocationStatus(StrEnum):
    """Where a regional quarantine allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalQuarantineAllocation:
    """One regional quarantine allocation, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    channel: str
    cost: float
    accuracy: float
    column: str
    window_days: int
    dataset_id: str
    status: RegionalQuarantineAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQuarantineAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalQuarantineAllocationStatus) -> bool:
        match self.status:
            case RegionalQuarantineAllocationStatus.DRAFT:
                return next_ == RegionalQuarantineAllocationStatus.ACTIVE or next_ == RegionalQuarantineAllocationStatus.SUSPENDED
            case RegionalQuarantineAllocationStatus.PENDING:
                match next_:
                    case RegionalQuarantineAllocationStatus.SUSPENDED | RegionalQuarantineAllocationStatus.CLOSED:
                        return True
                return False
            case RegionalQuarantineAllocationStatus.ACTIVE:
                return next_ == RegionalQuarantineAllocationStatus.SUSPENDED or next_ == RegionalQuarantineAllocationStatus.CLOSED
            case RegionalQuarantineAllocationStatus.SUSPENDED:
                match next_:
                    case RegionalQuarantineAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalQuarantineAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional quarantine allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional quarantine allocation'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.accuracy - self.cost, 2)

    def copy(self) -> RegionalQuarantineAllocation:
        return RegionalQuarantineAllocation(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            channel=self.channel,
            cost=self.cost,
            accuracy=self.accuracy,
            column=self.column,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_quarantine_allocation(code: str, name: str) -> RegionalQuarantineAllocation:
    """Starts a regional quarantine allocation in status draft."""
    return RegionalQuarantineAllocation(
        code=code,
        name=name,
        sequence=0,
        channel="",
        cost=0.0,
        accuracy=0.0,
        column="",
        window_days=0,
        dataset_id="",
        status=RegionalQuarantineAllocationStatus.DRAFT,
    )


class RegionalQuarantineAllocationRule(Protocol):
    """A rule a regional quarantine allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQuarantineAllocation) -> list[str]: ...


@dataclass
class RegionalQuarantineAllocationRequiredCodeRule:
    message: str

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantineAllocationRequiredColumnRule:
    message: str

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQuarantineAllocationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQuarantineAllocationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalQuarantineAllocationCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RegionalQuarantineAllocationChannelLengthRule:
    max_length: int

    def check(self, item: RegionalQuarantineAllocation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQuarantineAllocationValidator:
    """Runs every rule of a regional quarantine allocation."""

    rules: list[RegionalQuarantineAllocationRule]

    def validate(self, item: RegionalQuarantineAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQuarantineAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQuarantineAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_quarantine_allocation_validator() -> RegionalQuarantineAllocationValidator:
    return RegionalQuarantineAllocationValidator(
        rules=[RegionalQuarantineAllocationRequiredCodeRule(message="regional quarantine allocation needs a value"), RegionalQuarantineAllocationRequiredColumnRule(message="regional quarantine allocation needs a value"), RegionalQuarantineAllocationCodeLengthRule(max_length=16), RegionalQuarantineAllocationCodePrefixRule(prefix="REF"), RegionalQuarantineAllocationCostRangeRule(min=0.8, max=3827.4), RegionalQuarantineAllocationChannelLengthRule(max_length=80)],
    )


class RegionalQuarantineAllocationStore(Protocol):
    """Keeps regional quarantine allocations by code."""

    def find(self, code: str) -> RegionalQuarantineAllocation | None: ...

    def save(self, item: RegionalQuarantineAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQuarantineAllocation]: ...


@dataclass
class MemoryRegionalQuarantineAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQuarantineAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalQuarantineAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQuarantineAllocation) -> None:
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

    def list(self) -> list[RegionalQuarantineAllocation]:
        out: list[RegionalQuarantineAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_quarantine_allocation_store() -> RegionalQuarantineAllocationStore:
    return MemoryRegionalQuarantineAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalQuarantineAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQuarantineAllocationStore
    entries: dict[str, RegionalQuarantineAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQuarantineAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQuarantineAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQuarantineAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQuarantineAllocation]:
        return self.inner.list()


def new_cached_regional_quarantine_allocation_store(
    inner: MemoryRegionalQuarantineAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalQuarantineAllocationStore:
    return CachedRegionalQuarantineAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQuarantineAllocationQuery:
    """Selects regional quarantine allocations. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQuarantineAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQuarantineAllocation]) -> list[RegionalQuarantineAllocation]:
        matched: list[RegionalQuarantineAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_quarantine_allocations(
    store: RegionalQuarantineAllocationStore,
    query: RegionalQuarantineAllocationQuery,
) -> list[RegionalQuarantineAllocation]:
    return query.apply(store.list())


@dataclass
class RegionalQuarantineAllocationManager:
    """Moves regional quarantine allocations through their life cycle and keeps a journal of what it did."""

    store: RegionalQuarantineAllocationStore
    validator: RegionalQuarantineAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional quarantine allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalQuarantineAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional quarantine allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalQuarantineAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_regional_quarantine_allocation_manager(
    store: RegionalQuarantineAllocationStore,
    clock: Clock,
) -> RegionalQuarantineAllocationManager:
    return RegionalQuarantineAllocationManager(
        store=store,
        validator=default_regional_quarantine_allocation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_regional_quarantine_allocation_code(code: str) -> str:
    """Puts a regional quarantine allocation code in its canonical RQA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQA-"):
        return clean
    return f"RQA-{clean.replace(' ', '-')}"


def regional_quarantine_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_default_check_run_notices_for_allocation(items: list[DefaultCheckRunNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_regional_quarantine_allocations_from_notice(
    items: list[DefaultCheckRunNotice],
) -> list[RegionalQuarantineAllocation]:
    out: list[RegionalQuarantineAllocation] = []
    for item in items:
        derived = new_regional_quarantine_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_regional_quarantine_allocation(item: RegionalQuarantineAllocation) -> str:
    return tiered_check_run_checkpoint_bucket(item.net_exposure())
