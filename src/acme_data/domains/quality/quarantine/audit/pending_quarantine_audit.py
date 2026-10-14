"""Pending quarantine audits: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingQuarantineAuditStatus(StrEnum):
    """Where a pending quarantine audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingQuarantineAudit:
    """A pending quarantine audit. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    updated_at: int
    floor_value: float
    ends_at: int
    attributes: dict[str, str]
    status: PendingQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQuarantineAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingQuarantineAuditStatus) -> bool:
        match self.status:
            case PendingQuarantineAuditStatus.CREATED:
                return next_ == PendingQuarantineAuditStatus.PUBLISHED
            case PendingQuarantineAuditStatus.VALIDATED:
                return next_ == PendingQuarantineAuditStatus.PUBLISHED
            case PendingQuarantineAuditStatus.PUBLISHED:
                return next_ == PendingQuarantineAuditStatus.RETIRED
        return False

    def move_to(self, next_: PendingQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.floor_value * float(self.updated_at), 2)

    def copy(self) -> PendingQuarantineAudit:
        return PendingQuarantineAudit(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            ends_at=self.ends_at,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_quarantine_audit(code: str, name: str) -> PendingQuarantineAudit:
    """Starts a pending quarantine audit in status created."""
    return PendingQuarantineAudit(
        code=code,
        name=name,
        batch_size=0,
        updated_at=0,
        floor_value=0.0,
        ends_at=0,
        attributes={},
        status=PendingQuarantineAuditStatus.CREATED,
    )


class PendingQuarantineAuditRule(Protocol):
    """A rule a pending quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: PendingQuarantineAudit) -> list[str]: ...


@dataclass
class PendingQuarantineAuditBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingQuarantineAudit) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class PendingQuarantineAuditCodeLengthRule:
    max_length: int

    def check(self, item: PendingQuarantineAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQuarantineAuditRequiredNameRule:
    message: str

    def check(self, item: PendingQuarantineAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQuarantineAuditValidator:
    """Runs every rule of a pending quarantine audit."""

    rules: list[PendingQuarantineAuditRule]

    def validate(self, item: PendingQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_quarantine_audit_validator() -> PendingQuarantineAuditValidator:
    return PendingQuarantineAuditValidator(
        rules=[PendingQuarantineAuditBatchSizeRangeRule(min=80, max=86400), PendingQuarantineAuditCodeLengthRule(max_length=86400), PendingQuarantineAuditRequiredNameRule(message="pending quarantine audit needs this field")],
    )


class PendingQuarantineAuditStore(Protocol):
    """Keeps pending quarantine audits by code."""

    def find(self, code: str) -> PendingQuarantineAudit | None: ...

    def save(self, item: PendingQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQuarantineAudit]: ...


@dataclass
class MemoryPendingQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> PendingQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQuarantineAudit) -> None:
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

    def list(self) -> list[PendingQuarantineAudit]:
        out: list[PendingQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_quarantine_audit_store() -> PendingQuarantineAuditStore:
    return MemoryPendingQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedPendingQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQuarantineAuditStore
    entries: dict[str, PendingQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQuarantineAudit]:
        return self.inner.list()


def new_cached_pending_quarantine_audit_store(
    inner: MemoryPendingQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> PendingQuarantineAuditStore:
    return CachedPendingQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQuarantineAuditQuery:
    """Selects pending quarantine audits. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQuarantineAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQuarantineAudit]) -> list[PendingQuarantineAudit]:
        matched: list[PendingQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_quarantine_audits(
    store: PendingQuarantineAuditStore,
    query: PendingQuarantineAuditQuery,
) -> list[PendingQuarantineAudit]:
    return query.apply(store.list())


class PendingQuarantineAuditModifier(Protocol):
    """One step of the pending quarantine audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float: ...


@dataclass
class NamePendingQuarantineAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingQuarantineAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingQuarantineAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQuarantineAuditEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentPendingQuarantineAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQuarantineAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQuarantineAuditEngine:
    """Runs the pending quarantine audit steps in order and keeps a trace of each."""

    steps: list[PendingQuarantineAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingQuarantineAudit) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQuarantineAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_quarantine_audit_engine(flags: Registry) -> PendingQuarantineAuditEngine:
    return PendingQuarantineAuditEngine(
        steps=[NamePendingQuarantineAuditAdjuster(factors={"west": 1.29}), CapPendingQuarantineAuditAdjuster(cap=42695.0), FlaggedPendingQuarantineAuditAdjuster(flags=flags, flag="pending-quarantine-audit-pending", percent=-9.9), PendingQuarantineAuditEndsAtOffsetAdjuster(weight=0.71), PercentPendingQuarantineAuditAdjuster(percent=-5.2)],
        trace=[],
        floor=4.3,
        ceiling=53277.1,
    )


@dataclass
class PendingQuarantineAuditView:
    """How screens and exports show a pending quarantine audit."""

    code: str
    name: str
    batch_size: str
    updated_at_text: str
    floor_value_text: str
    ends_at: str
    status_label: str


def to_pending_quarantine_audit_view(item: PendingQuarantineAudit) -> PendingQuarantineAuditView:
    return PendingQuarantineAuditView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        updated_at_text=str(item.updated_at),
        floor_value_text=format(item.floor_value, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_quarantine_audit_views(items: list[PendingQuarantineAudit]) -> list[PendingQuarantineAuditView]:
    views: list[PendingQuarantineAuditView] = []
    for item in items:
        views.append(to_pending_quarantine_audit_view(item))
    return views


def sum_pending_quarantine_audit_view(view: PendingQuarantineAuditView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_updated_at = int(view.updated_at_text)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_batch_size) + float(parsed_updated_at) + parsed_floor_value


@dataclass
class PendingQuarantineAuditReport:
    """Totals of pending quarantine audits by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_quarantine_audit_report(
    title: str,
    items: list[PendingQuarantineAudit],
    clock: Clock,
) -> PendingQuarantineAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingQuarantineAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_quarantine_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-quarantine-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_quarantine_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_quarantine_audit(score: float) -> str:
    """Names the band a pending quarantine audit score falls in."""
    if score < 37.2:
        return "high"
    if score < 81.0:
        return "watch"
    if score < 82.4:
        return "medium"
    return "critical"


def pending_quarantine_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24427.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24427.0:
            break
        spent += amount
        accepted += 1
    return accepted
