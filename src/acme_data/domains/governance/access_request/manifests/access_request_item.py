"""Access request items: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.policy.audit_allocation import (
    AuditAllocation,
    normalize_audit_allocation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AccessRequestItemStatus(StrEnum):
    """Where a access request item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestItem:
    """A access request item as the access request team keeps it."""

    code: str
    label: str
    unit: str
    amount: float
    margin: float
    floor_value: float
    duration_minutes: int
    maximum: float
    pinned: bool
    partition: str
    status: AccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestItemStatus) -> bool:
        match self.status:
            case AccessRequestItemStatus.OPEN:
                return next_ == AccessRequestItemStatus.ARCHIVED
            case AccessRequestItemStatus.IN_REVIEW:
                return next_ == AccessRequestItemStatus.RESOLVED or next_ == AccessRequestItemStatus.ARCHIVED
            case AccessRequestItemStatus.RESOLVED:
                match next_:
                    case AccessRequestItemStatus.REOPENED | AccessRequestItemStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestItemStatus.REOPENED:
                match next_:
                    case AccessRequestItemStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'access request item'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.duration_minutes) + self.amount, 2)

    def copy(self) -> AccessRequestItem:
        return AccessRequestItem(
            code=self.code,
            label=self.label,
            unit=self.unit,
            amount=self.amount,
            margin=self.margin,
            floor_value=self.floor_value,
            duration_minutes=self.duration_minutes,
            maximum=self.maximum,
            pinned=self.pinned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_access_request_item(code: str, label: str) -> AccessRequestItem:
    """Starts a access request item in status open."""
    return AccessRequestItem(
        code=code,
        label=label,
        unit="",
        amount=0.0,
        margin=0.0,
        floor_value=0.0,
        duration_minutes=0,
        maximum=0.0,
        pinned=False,
        partition="",
        status=AccessRequestItemStatus.OPEN,
    )


class AccessRequestItemRule(Protocol):
    """A rule a access request item must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestItem) -> list[str]: ...


@dataclass
class AccessRequestItemCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestItemAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AccessRequestItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class AccessRequestItemRequiredPartitionRule:
    message: str

    def check(self, item: AccessRequestItem) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestItemRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestItem) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestItemRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestItemRequiredUnitRule:
    message: str

    def check(self, item: AccessRequestItem) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestItemValidator:
    """Runs every rule of a access request item."""

    rules: list[AccessRequestItemRule]

    def validate(self, item: AccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_item_validator() -> AccessRequestItemValidator:
    return AccessRequestItemValidator(
        rules=[AccessRequestItemCodePrefixRule(prefix="X"), AccessRequestItemAllowedLabelRule(allowed=[]), AccessRequestItemRequiredPartitionRule(message="access request item needs a value"), AccessRequestItemRequiredLabelRule(message="access request item needs a value"), AccessRequestItemRequiredCodeRule(message="access request item needs an entry"), AccessRequestItemRequiredUnitRule(message="access request item needs a value")],
    )


class AccessRequestItemStore(Protocol):
    """Keeps access request items by code."""

    def find(self, code: str) -> AccessRequestItem | None: ...

    def save(self, item: AccessRequestItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestItem]: ...


@dataclass
class MemoryAccessRequestItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestItem]
    order: list[str]

    def find(self, code: str) -> AccessRequestItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestItem) -> None:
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

    def list(self) -> list[AccessRequestItem]:
        out: list[AccessRequestItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_item_store() -> AccessRequestItemStore:
    return MemoryAccessRequestItemStore(items={}, order=[])


@dataclass
class CachedAccessRequestItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestItemStore
    entries: dict[str, AccessRequestItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestItem]:
        return self.inner.list()


def new_cached_access_request_item_store(
    inner: MemoryAccessRequestItemStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestItemStore:
    return CachedAccessRequestItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AccessRequestItemQuery:
    """Selects access request items. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestItem) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestItem]) -> list[AccessRequestItem]:
        matched: list[AccessRequestItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_items(
    store: AccessRequestItemStore,
    query: AccessRequestItemQuery,
) -> list[AccessRequestItem]:
    return query.apply(store.list())


class AccessRequestItemFactor(Protocol):
    """One step of the access request item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestItem, value: float) -> float: ...


@dataclass
class FlaggedAccessRequestItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAccessRequestItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AccessRequestItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAccessRequestItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AccessRequestItemEngine:
    """Runs the access request item steps in order and keeps a trace of each."""

    steps: list[AccessRequestItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AccessRequestItem) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[AccessRequestItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_access_request_item_engine(flags: Registry) -> AccessRequestItemEngine:
    return AccessRequestItemEngine(
        steps=[FlaggedAccessRequestItemAdjuster(flags=flags, flag="access-request-item-fallback", percent=0.5), PercentAccessRequestItemAdjuster(percent=24.4), RoundingAccessRequestItemAdjuster(step=0.5)],
        trace=[],
        floor=3.3,
        ceiling=64767.3,
    )


def access_request_item_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_audit_allocations_for_item(items: list[AuditAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_access_request_items_from_allocation(items: list[AuditAllocation]) -> list[AccessRequestItem]:
    out: list[AccessRequestItem] = []
    for item in items:
        derived = new_access_request_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_access_request_item(item: AccessRequestItem) -> str:
    return normalize_audit_allocation_code(item.code)
