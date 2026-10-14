"""Audit ledgers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AuditLedgerStatus(StrEnum):
    """Where a audit ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditLedger:
    """A audit ledger. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    duration_minutes: int
    retries: int
    segment: str
    status: AuditLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditLedgerStatus) -> bool:
        match self.status:
            case AuditLedgerStatus.DRAFT:
                match next_:
                    case AuditLedgerStatus.SUSPENDED:
                        return True
                return False
            case AuditLedgerStatus.PENDING:
                match next_:
                    case AuditLedgerStatus.ACTIVE | AuditLedgerStatus.CLOSED:
                        return True
                return False
            case AuditLedgerStatus.ACTIVE:
                match next_:
                    case AuditLedgerStatus.SUSPENDED:
                        return True
                return False
            case AuditLedgerStatus.SUSPENDED:
                match next_:
                    case AuditLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.retries) * float(self.duration_minutes), 2)

    def copy(self) -> AuditLedger:
        return AuditLedger(
            code=self.code,
            label=self.label,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            retries=self.retries,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_audit_ledger(code: str, label: str) -> AuditLedger:
    """Starts a audit ledger in status draft."""
    return AuditLedger(
        code=code,
        label=label,
        visible=False,
        duration_minutes=0,
        retries=0,
        segment="",
        status=AuditLedgerStatus.DRAFT,
    )


class AuditLedgerRule(Protocol):
    """A rule a audit ledger must pass. Check returns its problems, or none."""

    def check(self, item: AuditLedger) -> list[str]: ...


@dataclass
class AuditLedgerSegmentLengthRule:
    max_length: int

    def check(self, item: AuditLedger) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditLedgerRequiredCodeRule:
    message: str

    def check(self, item: AuditLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditLedgerCodePrefixRule:
    prefix: str

    def check(self, item: AuditLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AuditLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class AuditLedgerVisibleGuardRule:
    limit: int

    def check(self, item: AuditLedger) -> list[str]:
        if item.visible and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while visible"]
        return []


@dataclass
class AuditLedgerRequiredSegmentRule:
    message: str

    def check(self, item: AuditLedger) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditLedgerValidator:
    """Runs every rule of a audit ledger."""

    rules: list[AuditLedgerRule]

    def validate(self, item: AuditLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_ledger_validator() -> AuditLedgerValidator:
    return AuditLedgerValidator(
        rules=[AuditLedgerSegmentLengthRule(max_length=32), AuditLedgerRequiredCodeRule(message="audit ledger needs this field"), AuditLedgerCodePrefixRule(prefix="ACM"), AuditLedgerAllowedCodeRule(allowed=["adaptive", "lenient", "default"]), AuditLedgerVisibleGuardRule(limit=64), AuditLedgerRequiredSegmentRule(message="audit ledger needs this field")],
    )


class AuditLedgerStore(Protocol):
    """Keeps audit ledgers by code."""

    def find(self, code: str) -> AuditLedger | None: ...

    def save(self, item: AuditLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditLedger]: ...


@dataclass
class MemoryAuditLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditLedger]
    order: list[str]

    def find(self, code: str) -> AuditLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditLedger) -> None:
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

    def list(self) -> list[AuditLedger]:
        out: list[AuditLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_ledger_store() -> AuditLedgerStore:
    return MemoryAuditLedgerStore(items={}, order=[])


@dataclass
class CachedAuditLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditLedgerStore
    entries: dict[str, AuditLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditLedger]:
        return self.inner.list()


def new_cached_audit_ledger_store(inner: MemoryAuditLedgerStore, ttl: int, clock: Clock) -> AuditLedgerStore:
    return CachedAuditLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditLedgerQuery:
    """Selects audit ledgers. Empty fields match all."""

    segment: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditLedger]) -> list[AuditLedger]:
        matched: list[AuditLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_ledgers(store: AuditLedgerStore, query: AuditLedgerQuery) -> list[AuditLedger]:
    return query.apply(store.list())


class AuditLedgerFactor(Protocol):
    """One step of the audit ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditLedger, value: float) -> float: ...


@dataclass
class FlaggedAuditLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAuditLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentAuditLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AuditLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AuditLedgerEngine:
    """Runs the audit ledger steps in order and keeps a trace of each."""

    steps: list[AuditLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AuditLedger) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[AuditLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_audit_ledger_engine(flags: Registry) -> AuditLedgerEngine:
    return AuditLedgerEngine(
        steps=[FlaggedAuditLedgerAdjuster(flags=flags, flag="audit-ledger-weighted", percent=-7.4), RoundingAuditLedgerAdjuster(step=0.1), MinimumAuditLedgerAdjuster(minimum=47.6), SegmentAuditLedgerAdjuster(factors={"retail": 0.85})],
        trace=[],
        floor=3.4,
        ceiling=50050.0,
    )


def audit_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def audit_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84397.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84397.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_audit_ledger(score: float) -> str:
    """Names the band a audit ledger score falls in."""
    if score < 3.0:
        return "high"
    if score < 71.8:
        return "watch"
    if score < 87.8:
        return "medium"
    if score < 90.0:
        return "elevated"
    return "ok"
