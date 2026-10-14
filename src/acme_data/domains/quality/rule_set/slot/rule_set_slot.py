"""Rule set slots: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.template.quarantine_audit import QuarantineAudit
from acme_data.domains.quality.quarantine.template.quarantine_policy import quarantine_policy_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RuleSetSlotStatus(StrEnum):
    """Where a rule set slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetSlot:
    """One rule set slot, with what the planners need to act on it."""

    code: str
    name: str
    ends_at: int
    bytes_scanned: int
    maximum: float
    archived: bool
    grace_days: int
    status: RuleSetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetSlotStatus) -> bool:
        match self.status:
            case RuleSetSlotStatus.NEW:
                return next_ == RuleSetSlotStatus.RUNNING or next_ == RuleSetSlotStatus.DONE
            case RuleSetSlotStatus.QUEUED:
                match next_:
                    case RuleSetSlotStatus.RUNNING:
                        return True
                return False
            case RuleSetSlotStatus.RUNNING:
                match next_:
                    case RuleSetSlotStatus.DONE | RuleSetSlotStatus.FAILED:
                        return True
                return False
            case RuleSetSlotStatus.DONE:
                match next_:
                    case RuleSetSlotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rule set slot'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + float(self.bytes_scanned), 2)

    def copy(self) -> RuleSetSlot:
        return RuleSetSlot(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            archived=self.archived,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_slot(code: str, name: str) -> RuleSetSlot:
    """Starts a rule set slot in status new."""
    return RuleSetSlot(
        code=code,
        name=name,
        ends_at=0,
        bytes_scanned=0,
        maximum=0.0,
        archived=False,
        grace_days=0,
        status=RuleSetSlotStatus.NEW,
    )


class RuleSetSlotRule(Protocol):
    """A rule a rule set slot must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetSlot) -> list[str]: ...


@dataclass
class RuleSetSlotAllowedNameRule:
    allowed: list[str]

    def check(self, item: RuleSetSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class RuleSetSlotCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetSlotArchivedGuardRule:
    limit: int

    def check(self, item: RuleSetSlot) -> list[str]:
        if item.archived and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class RuleSetSlotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetSlot) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class RuleSetSlotValidator:
    """Runs every rule of a rule set slot."""

    rules: list[RuleSetSlotRule]

    def validate(self, item: RuleSetSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_slot_validator() -> RuleSetSlotValidator:
    return RuleSetSlotValidator(
        rules=[RuleSetSlotAllowedNameRule(allowed=["pending"]), RuleSetSlotCodePrefixRule(prefix="ACM"), RuleSetSlotArchivedGuardRule(limit=16), RuleSetSlotBytesScannedRangeRule(min=64, max=3600)],
    )


class RuleSetSlotStore(Protocol):
    """Keeps rule set slots by code."""

    def find(self, code: str) -> RuleSetSlot | None: ...

    def save(self, item: RuleSetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetSlot]: ...


@dataclass
class MemoryRuleSetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetSlot]
    order: list[str]

    def find(self, code: str) -> RuleSetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetSlot) -> None:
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

    def list(self) -> list[RuleSetSlot]:
        out: list[RuleSetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_slot_store() -> RuleSetSlotStore:
    return MemoryRuleSetSlotStore(items={}, order=[])


@dataclass
class CachedRuleSetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetSlotStore
    entries: dict[str, RuleSetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetSlot]:
        return self.inner.list()


def new_cached_rule_set_slot_store(inner: MemoryRuleSetSlotStore, ttl: int, clock: Clock) -> RuleSetSlotStore:
    return CachedRuleSetSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetSlotQuery:
    """Selects rule set slots. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetSlot]) -> list[RuleSetSlot]:
        matched: list[RuleSetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_slots(store: RuleSetSlotStore, query: RuleSetSlotQuery) -> list[RuleSetSlot]:
    return query.apply(store.list())


def rule_set_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_rule_set_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rule_set_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50357.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50357.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_quarantine_audits_for_slot(items: list[QuarantineAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rule_set_slots_from_audit(items: list[QuarantineAudit]) -> list[RuleSetSlot]:
    out: list[RuleSetSlot] = []
    for item in items:
        derived = new_rule_set_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_rule_set_slot(item: RuleSetSlot) -> float:
    return quarantine_policy_weight(8, True)
