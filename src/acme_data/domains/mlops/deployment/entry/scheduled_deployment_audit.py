"""Scheduled deployment audits: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.batch.manual_rollback_batch import manual_rollback_batch_weight
from acme_data.domains.mlops.rollback.batch.regional_rollback_window import RegionalRollbackWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDeploymentAuditStatus(StrEnum):
    """Where a scheduled deployment audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledDeploymentAudit:
    """A scheduled deployment audit as the deployment team keeps it."""

    code: str
    label: str
    contact_email: str
    visible: bool
    retries: int
    priority: int
    summary: str
    status: ScheduledDeploymentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentAuditStatus) -> bool:
        match self.status:
            case ScheduledDeploymentAuditStatus.OPEN:
                match next_:
                    case ScheduledDeploymentAuditStatus.IN_REVIEW | ScheduledDeploymentAuditStatus.RESOLVED:
                        return True
                return False
            case ScheduledDeploymentAuditStatus.IN_REVIEW:
                return next_ == ScheduledDeploymentAuditStatus.REOPENED
            case ScheduledDeploymentAuditStatus.RESOLVED:
                return next_ == ScheduledDeploymentAuditStatus.ARCHIVED
            case ScheduledDeploymentAuditStatus.REOPENED:
                match next_:
                    case ScheduledDeploymentAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.priority) + float(self.retries), 2)

    def copy(self) -> ScheduledDeploymentAudit:
        return ScheduledDeploymentAudit(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            visible=self.visible,
            retries=self.retries,
            priority=self.priority,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_deployment_audit(code: str, label: str) -> ScheduledDeploymentAudit:
    """Starts a scheduled deployment audit in status open."""
    return ScheduledDeploymentAudit(
        code=code,
        label=label,
        contact_email="",
        visible=False,
        retries=0,
        priority=0,
        summary="",
        status=ScheduledDeploymentAuditStatus.OPEN,
    )


class ScheduledDeploymentAuditStore(Protocol):
    """Keeps scheduled deployment audits by code."""

    def find(self, code: str) -> ScheduledDeploymentAudit | None: ...

    def save(self, item: ScheduledDeploymentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentAudit]: ...


@dataclass
class MemoryScheduledDeploymentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentAudit) -> None:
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

    def list(self) -> list[ScheduledDeploymentAudit]:
        out: list[ScheduledDeploymentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_audit_store() -> ScheduledDeploymentAuditStore:
    return MemoryScheduledDeploymentAuditStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentAuditStore
    entries: dict[str, ScheduledDeploymentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentAudit]:
        return self.inner.list()


def new_cached_scheduled_deployment_audit_store(
    inner: MemoryScheduledDeploymentAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentAuditStore:
    return CachedScheduledDeploymentAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentAuditQuery:
    """Selects scheduled deployment audits. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentAudit]) -> list[ScheduledDeploymentAudit]:
        matched: list[ScheduledDeploymentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_audits(
    store: ScheduledDeploymentAuditStore,
    query: ScheduledDeploymentAuditQuery,
) -> list[ScheduledDeploymentAudit]:
    return query.apply(store.list())


class ScheduledDeploymentAuditFactor(Protocol):
    """One step of the scheduled deployment audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentAudit, value: float) -> float: ...


@dataclass
class CapScheduledDeploymentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledDeploymentAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeploymentAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledDeploymentAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDeploymentAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledDeploymentAuditRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ScheduledDeploymentAudit, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class ScheduledDeploymentAuditEngine:
    """Runs the scheduled deployment audit steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledDeploymentAudit) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ScheduledDeploymentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_deployment_audit_engine() -> ScheduledDeploymentAuditEngine:
    return ScheduledDeploymentAuditEngine(
        steps=[CapScheduledDeploymentAuditAdjuster(cap=7851.0), RoundingScheduledDeploymentAuditAdjuster(step=5.0), MinimumScheduledDeploymentAuditAdjuster(minimum=24.1), ScheduledDeploymentAuditRetriesOffsetAdjuster(weight=0.61)],
        trace=[],
        floor=2.9,
        ceiling=23415.5,
    )


@dataclass
class ScheduledDeploymentAuditReport:
    """Totals of scheduled deployment audits by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_deployment_audit_report(
    title: str,
    items: list[ScheduledDeploymentAudit],
    clock: Clock,
) -> ScheduledDeploymentAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledDeploymentAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_deployment_audit_code(code: str) -> str:
    """Puts a scheduled deployment audit code in its canonical SDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDA-"):
        return clean
    return f"SDA-{clean.replace(' ', '-')}"


def scheduled_deployment_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_scheduled_deployment_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_deployment_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6544.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6544.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_rollback_windows_for_audit(items: list[RegionalRollbackWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_deployment_audits_from_window(
    items: list[RegionalRollbackWindow],
) -> list[ScheduledDeploymentAudit]:
    out: list[ScheduledDeploymentAudit] = []
    for item in items:
        derived = new_scheduled_deployment_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_scheduled_deployment_audit(item: ScheduledDeploymentAudit) -> float:
    return manual_rollback_batch_weight(7, True)
