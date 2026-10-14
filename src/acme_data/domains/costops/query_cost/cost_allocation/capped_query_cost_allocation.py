"""Capped query cost allocations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CappedQueryCostAllocationStatus(StrEnum):
    """Where a capped query cost allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedQueryCostAllocation:
    """A capped query cost allocation. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    bytes_scanned: int
    minimum: float
    null_ratio: float
    created_at: int
    ends_at: int
    status: CappedQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryCostAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryCostAllocationStatus) -> bool:
        match self.status:
            case CappedQueryCostAllocationStatus.NEW:
                match next_:
                    case CappedQueryCostAllocationStatus.RUNNING:
                        return True
                return False
            case CappedQueryCostAllocationStatus.QUEUED:
                return next_ == CappedQueryCostAllocationStatus.RUNNING or next_ == CappedQueryCostAllocationStatus.DONE
            case CappedQueryCostAllocationStatus.RUNNING:
                match next_:
                    case CappedQueryCostAllocationStatus.DONE:
                        return True
                return False
            case CappedQueryCostAllocationStatus.DONE:
                return next_ == CappedQueryCostAllocationStatus.FAILED
        return False

    def move_to(self, next_: CappedQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.ends_at) * self.null_ratio, 2)

    def copy(self) -> CappedQueryCostAllocation:
        return CappedQueryCostAllocation(
            code=self.code,
            title=self.title,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            minimum=self.minimum,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_query_cost_allocation(code: str, title: str) -> CappedQueryCostAllocation:
    """Starts a capped query cost allocation in status new."""
    return CappedQueryCostAllocation(
        code=code,
        title=title,
        archived=False,
        bytes_scanned=0,
        minimum=0.0,
        null_ratio=0.0,
        created_at=0,
        ends_at=0,
        status=CappedQueryCostAllocationStatus.NEW,
    )


class CappedQueryCostAllocationRule(Protocol):
    """A rule a capped query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryCostAllocation) -> list[str]: ...


@dataclass
class CappedQueryCostAllocationRequiredTitleRule:
    message: str

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostAllocationRequiredCodeRule:
    message: str

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostAllocationTitleLengthRule:
    max_length: int

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryCostAllocationArchivedGuardRule:
    limit: int

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class CappedQueryCostAllocationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class CappedQueryCostAllocationCodePrefixRule:
    prefix: str

    def check(self, item: CappedQueryCostAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedQueryCostAllocationValidator:
    """Runs every rule of a capped query cost allocation."""

    rules: list[CappedQueryCostAllocationRule]

    def validate(self, item: CappedQueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_cost_allocation_validator() -> CappedQueryCostAllocationValidator:
    return CappedQueryCostAllocationValidator(
        rules=[CappedQueryCostAllocationRequiredTitleRule(message="capped query cost allocation needs this field"), CappedQueryCostAllocationRequiredCodeRule(message="capped query cost allocation needs this field"), CappedQueryCostAllocationTitleLengthRule(max_length=16), CappedQueryCostAllocationArchivedGuardRule(limit=255), CappedQueryCostAllocationBytesScannedRangeRule(min=120, max=3600), CappedQueryCostAllocationCodePrefixRule(prefix="ACM")],
    )


class CappedQueryCostAllocationStore(Protocol):
    """Keeps capped query cost allocations by code."""

    def find(self, code: str) -> CappedQueryCostAllocation | None: ...

    def save(self, item: CappedQueryCostAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryCostAllocation]: ...


@dataclass
class MemoryCappedQueryCostAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryCostAllocation]
    order: list[str]

    def find(self, code: str) -> CappedQueryCostAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryCostAllocation) -> None:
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

    def list(self) -> list[CappedQueryCostAllocation]:
        out: list[CappedQueryCostAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_cost_allocation_store() -> CappedQueryCostAllocationStore:
    return MemoryCappedQueryCostAllocationStore(items={}, order=[])


@dataclass
class CachedCappedQueryCostAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryCostAllocationStore
    entries: dict[str, CappedQueryCostAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryCostAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryCostAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryCostAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryCostAllocation]:
        return self.inner.list()


def new_cached_capped_query_cost_allocation_store(
    inner: MemoryCappedQueryCostAllocationStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryCostAllocationStore:
    return CachedCappedQueryCostAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryCostAllocationQuery:
    """Selects capped query cost allocations. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryCostAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryCostAllocation]) -> list[CappedQueryCostAllocation]:
        matched: list[CappedQueryCostAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_cost_allocations(
    store: CappedQueryCostAllocationStore,
    query: CappedQueryCostAllocationQuery,
) -> list[CappedQueryCostAllocation]:
    return query.apply(store.list())


class CappedQueryCostAllocationStep(Protocol):
    """One step of the capped query cost allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float: ...


@dataclass
class RoundingCappedQueryCostAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleCappedQueryCostAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedQueryCostAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedQueryCostAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedQueryCostAllocationCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: CappedQueryCostAllocation, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class CappedQueryCostAllocationEngine:
    """Runs the capped query cost allocation steps in order and keeps a trace of each."""

    steps: list[CappedQueryCostAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedQueryCostAllocation) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[CappedQueryCostAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_query_cost_allocation_engine() -> CappedQueryCostAllocationEngine:
    return CappedQueryCostAllocationEngine(
        steps=[RoundingCappedQueryCostAllocationAdjuster(step=0.1), TitleCappedQueryCostAllocationAdjuster(factors={"central": 1.16, "south": 1.07, "online": 1.37}), MinimumCappedQueryCostAllocationAdjuster(minimum=3.0), PercentCappedQueryCostAllocationAdjuster(percent=-19.2), CappedQueryCostAllocationCreatedAtOffsetAdjuster(weight=1.63)],
        trace=[],
        floor=3.9,
        ceiling=83158.4,
    )


@dataclass
class CappedQueryCostAllocationView:
    """How screens and exports show a capped query cost allocation."""

    code: str
    title_text: str
    archived: str
    bytes_scanned: str
    minimum: str
    null_ratio: str
    created_at_text: str
    ends_at: str
    status_label: str


def to_capped_query_cost_allocation_view(item: CappedQueryCostAllocation) -> CappedQueryCostAllocationView:
    return CappedQueryCostAllocationView(
        code=item.code,
        title_text=item.title,
        archived=f"{item.archived}",
        bytes_scanned=str(item.bytes_scanned),
        minimum=format(item.minimum, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        created_at_text=str(item.created_at),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_query_cost_allocation_views(
    items: list[CappedQueryCostAllocation],
) -> list[CappedQueryCostAllocationView]:
    views: list[CappedQueryCostAllocationView] = []
    for item in items:
        views.append(to_capped_query_cost_allocation_view(item))
    return views


def sum_capped_query_cost_allocation_view(view: CappedQueryCostAllocationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_minimum = float(view.minimum)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_bytes_scanned) + parsed_minimum + parsed_null_ratio


@dataclass
class CappedQueryCostAllocationManager:
    """Moves capped query cost allocations through their life cycle and keeps a journal of what it did."""

    store: CappedQueryCostAllocationStore
    validator: CappedQueryCostAllocationValidator
    clock: Clock
    journal: list[str]
    engine: CappedQueryCostAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedQueryCostAllocationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedQueryCostAllocationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost allocation {code} not found")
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


def new_capped_query_cost_allocation_manager(
    store: CappedQueryCostAllocationStore,
    clock: Clock,
) -> CappedQueryCostAllocationManager:
    return CappedQueryCostAllocationManager(
        store=store,
        validator=default_capped_query_cost_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_query_cost_allocation_engine(),
    )


def merge_capped_query_cost_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_query_cost_allocation_code(code: str) -> str:
    """Puts a capped query cost allocation code in its canonical CQCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CQCA-"):
        return clean
    return f"CQCA-{clean.replace(' ', '-')}"


def capped_query_cost_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_query_cost_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41298.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41298.0:
            break
        spent += amount
        accepted += 1
    return accepted
