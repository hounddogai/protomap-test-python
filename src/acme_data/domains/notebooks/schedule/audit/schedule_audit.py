"""Schedule audits: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.milestone.cell_run_estimate import CellRunEstimate
from acme_data.domains.notebooks.cell_run.milestone.weighted_cell_run_preference import (
    normalize_weighted_cell_run_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleAuditStatus(StrEnum):
    """Where a schedule audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleAudit:
    """A schedule audit as the schedule team keeps it."""

    code: str
    name: str
    row_count: int
    contact_email: str
    approved: bool
    status: ScheduleAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleAuditStatus) -> bool:
        match self.status:
            case ScheduleAuditStatus.DRAFT:
                return next_ == ScheduleAuditStatus.CLOSED
            case ScheduleAuditStatus.PENDING:
                return next_ == ScheduleAuditStatus.ACTIVE or next_ == ScheduleAuditStatus.CLOSED
            case ScheduleAuditStatus.ACTIVE:
                return next_ == ScheduleAuditStatus.SUSPENDED or next_ == ScheduleAuditStatus.CLOSED
            case ScheduleAuditStatus.SUSPENDED:
                match next_:
                    case ScheduleAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> ScheduleAudit:
        return ScheduleAudit(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            contact_email=self.contact_email,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schedule_audit(code: str, name: str) -> ScheduleAudit:
    """Starts a schedule audit in status draft."""
    return ScheduleAudit(
        code=code,
        name=name,
        row_count=0,
        contact_email="",
        approved=False,
        status=ScheduleAuditStatus.DRAFT,
    )


class ScheduleAuditRule(Protocol):
    """A rule a schedule audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleAudit) -> list[str]: ...


@dataclass
class ScheduleAuditApprovedGuardRule:
    limit: int

    def check(self, item: ScheduleAudit) -> list[str]:
        if item.approved and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while approved"]
        return []


@dataclass
class ScheduleAuditContactEmailLengthRule:
    max_length: int

    def check(self, item: ScheduleAudit) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduleAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ScheduleAuditValidator:
    """Runs every rule of a schedule audit."""

    rules: list[ScheduleAuditRule]

    def validate(self, item: ScheduleAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_audit_validator() -> ScheduleAuditValidator:
    return ScheduleAuditValidator(
        rules=[ScheduleAuditApprovedGuardRule(limit=80), ScheduleAuditContactEmailLengthRule(max_length=3600), ScheduleAuditAllowedCodeRule(allowed=["capped"])],
    )


class ScheduleAuditStore(Protocol):
    """Keeps schedule audits by code."""

    def find(self, code: str) -> ScheduleAudit | None: ...

    def save(self, item: ScheduleAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleAudit]: ...


@dataclass
class MemoryScheduleAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleAudit]
    order: list[str]

    def find(self, code: str) -> ScheduleAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleAudit) -> None:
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

    def list(self) -> list[ScheduleAudit]:
        out: list[ScheduleAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_audit_store() -> ScheduleAuditStore:
    return MemoryScheduleAuditStore(items={}, order=[])


@dataclass
class CachedScheduleAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleAuditStore
    entries: dict[str, ScheduleAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleAudit]:
        return self.inner.list()


def new_cached_schedule_audit_store(inner: MemoryScheduleAuditStore, ttl: int, clock: Clock) -> ScheduleAuditStore:
    return CachedScheduleAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleAuditQuery:
    """Selects schedule audits. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleAudit]) -> list[ScheduleAudit]:
        matched: list[ScheduleAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_audits(store: ScheduleAuditStore, query: ScheduleAuditQuery) -> list[ScheduleAudit]:
    return query.apply(store.list())


class ScheduleAuditAdjuster(Protocol):
    """One step of the schedule audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleAudit, value: float) -> float: ...


@dataclass
class FlaggedScheduleAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduleAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduleAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameScheduleAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduleAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduleAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleAuditEngine:
    """Runs the schedule audit steps in order and keeps a trace of each."""

    steps: list[ScheduleAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduleAudit) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduleAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schedule_audit_engine(flags: Registry) -> ScheduleAuditEngine:
    return ScheduleAuditEngine(
        steps=[FlaggedScheduleAuditAdjuster(flags=flags, flag="schedule-audit-adaptive", percent=5.8), PercentScheduleAuditAdjuster(percent=15.9), TieredScheduleAuditAdjuster(bounds=[954.0, 4294.0, 8117.0], rates=[1.13, 0.93, 0.81]), NameScheduleAuditAdjuster(factors={"north": 1.27, "online": 1.11, "west": 1.38}), CapScheduleAuditAdjuster(cap=42552.0)],
        trace=[],
        floor=2.0,
        ceiling=7497.6,
    )


def schedule_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def schedule_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_schedule_audit(score: float) -> str:
    """Names the band a schedule audit score falls in."""
    if score < 37.0:
        return "medium"
    if score < 55.3:
        return "critical"
    if score < 78.7:
        return "elevated"
    return "ok"


def probe_schedule_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cell_run_estimates_for_audit(items: list[CellRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_schedule_audits_from_estimate(items: list[CellRunEstimate]) -> list[ScheduleAudit]:
    out: list[ScheduleAudit] = []
    for item in items:
        derived = new_schedule_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_schedule_audit(item: ScheduleAudit) -> str:
    return normalize_weighted_cell_run_preference_code(item.code)
