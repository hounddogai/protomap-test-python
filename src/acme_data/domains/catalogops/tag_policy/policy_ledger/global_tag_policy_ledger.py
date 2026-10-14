"""Global tag policy ledgers: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalTagPolicyLedgerStatus(StrEnum):
    """Where a global tag policy ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalTagPolicyLedger:
    """One global tag policy ledger, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    floor_value: float
    unit: str
    status: GlobalTagPolicyLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyLedgerStatus) -> bool:
        match self.status:
            case GlobalTagPolicyLedgerStatus.OPEN:
                return next_ == GlobalTagPolicyLedgerStatus.REOPENED
            case GlobalTagPolicyLedgerStatus.IN_REVIEW:
                return next_ == GlobalTagPolicyLedgerStatus.REOPENED
            case GlobalTagPolicyLedgerStatus.RESOLVED:
                return next_ == GlobalTagPolicyLedgerStatus.ARCHIVED
            case GlobalTagPolicyLedgerStatus.REOPENED:
                match next_:
                    case GlobalTagPolicyLedgerStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTagPolicyLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_volume(self) -> float:
        return round(self.threshold + self.floor_value, 2)

    def copy(self) -> GlobalTagPolicyLedger:
        return GlobalTagPolicyLedger(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            floor_value=self.floor_value,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_tag_policy_ledger(code: str, title: str) -> GlobalTagPolicyLedger:
    """Starts a global tag policy ledger in status open."""
    return GlobalTagPolicyLedger(
        code=code,
        title=title,
        threshold=0.0,
        floor_value=0.0,
        unit="",
        status=GlobalTagPolicyLedgerStatus.OPEN,
    )


class GlobalTagPolicyLedgerRule(Protocol):
    """A rule a global tag policy ledger must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyLedger) -> list[str]: ...


@dataclass
class GlobalTagPolicyLedgerThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalTagPolicyLedger) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class GlobalTagPolicyLedgerCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTagPolicyLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTagPolicyLedgerRequiredUnitRule:
    message: str

    def check(self, item: GlobalTagPolicyLedger) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyLedgerValidator:
    """Runs every rule of a global tag policy ledger."""

    rules: list[GlobalTagPolicyLedgerRule]

    def validate(self, item: GlobalTagPolicyLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTagPolicyLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_ledger_validator() -> GlobalTagPolicyLedgerValidator:
    return GlobalTagPolicyLedgerValidator(
        rules=[GlobalTagPolicyLedgerThresholdRangeRule(min=4.2, max=4399.2), GlobalTagPolicyLedgerCodePrefixRule(prefix="OPS"), GlobalTagPolicyLedgerRequiredUnitRule(message="global tag policy ledger needs an entry")],
    )


class GlobalTagPolicyLedgerStore(Protocol):
    """Keeps global tag policy ledgers by code."""

    def find(self, code: str) -> GlobalTagPolicyLedger | None: ...

    def save(self, item: GlobalTagPolicyLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTagPolicyLedger]: ...


@dataclass
class MemoryGlobalTagPolicyLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTagPolicyLedger]
    order: list[str]

    def find(self, code: str) -> GlobalTagPolicyLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTagPolicyLedger) -> None:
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

    def list(self) -> list[GlobalTagPolicyLedger]:
        out: list[GlobalTagPolicyLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_tag_policy_ledger_store() -> GlobalTagPolicyLedgerStore:
    return MemoryGlobalTagPolicyLedgerStore(items={}, order=[])


@dataclass
class CachedGlobalTagPolicyLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTagPolicyLedgerStore
    entries: dict[str, GlobalTagPolicyLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTagPolicyLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTagPolicyLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTagPolicyLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTagPolicyLedger]:
        return self.inner.list()


def new_cached_global_tag_policy_ledger_store(
    inner: MemoryGlobalTagPolicyLedgerStore,
    ttl: int,
    clock: Clock,
) -> GlobalTagPolicyLedgerStore:
    return CachedGlobalTagPolicyLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTagPolicyLedgerQuery:
    """Selects global tag policy ledgers. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTagPolicyLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTagPolicyLedger]) -> list[GlobalTagPolicyLedger]:
        matched: list[GlobalTagPolicyLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_tag_policy_ledgers(
    store: GlobalTagPolicyLedgerStore,
    query: GlobalTagPolicyLedgerQuery,
) -> list[GlobalTagPolicyLedger]:
    return query.apply(store.list())


def global_tag_policy_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51709.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51709.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_tag_policy_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_tag_policy_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_global_tag_policy_ledger_code(code: str) -> str:
    """Puts a global tag policy ledger code in its canonical GTPL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTPL-"):
        return clean
    return f"GTPL-{clean.replace(' ', '-')}"
