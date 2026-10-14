"""Primary schema audits: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_audit.lenient_topic_agreement import (
    LenientTopicAgreement,
    lenient_topic_agreement_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySchemaAuditStatus(StrEnum):
    """Where a primary schema audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimarySchemaAudit:
    """One primary schema audit, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    amount: float
    floor_value: float
    owner_id: str
    dataset_id: str
    owner_team: str
    status: PrimarySchemaAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaAuditStatus) -> bool:
        match self.status:
            case PrimarySchemaAuditStatus.PLANNED:
                return next_ == PrimarySchemaAuditStatus.CANCELLED
            case PrimarySchemaAuditStatus.SCHEDULED:
                return next_ == PrimarySchemaAuditStatus.COMPLETED
            case PrimarySchemaAuditStatus.IN_PROGRESS:
                return next_ == PrimarySchemaAuditStatus.COMPLETED or next_ == PrimarySchemaAuditStatus.CANCELLED
            case PrimarySchemaAuditStatus.COMPLETED:
                match next_:
                    case PrimarySchemaAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySchemaAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(self.floor_value + self.drift, 2)

    def copy(self) -> PrimarySchemaAudit:
        return PrimarySchemaAudit(
            code=self.code,
            title=self.title,
            drift=self.drift,
            amount=self.amount,
            floor_value=self.floor_value,
            owner_id=self.owner_id,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_schema_audit(code: str, title: str) -> PrimarySchemaAudit:
    """Starts a primary schema audit in status planned."""
    return PrimarySchemaAudit(
        code=code,
        title=title,
        drift=0.0,
        amount=0.0,
        floor_value=0.0,
        owner_id="",
        dataset_id="",
        owner_team="",
        status=PrimarySchemaAuditStatus.PLANNED,
    )


class PrimarySchemaAuditStore(Protocol):
    """Keeps primary schema audits by code."""

    def find(self, code: str) -> PrimarySchemaAudit | None: ...

    def save(self, item: PrimarySchemaAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySchemaAudit]: ...


@dataclass
class MemoryPrimarySchemaAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySchemaAudit]
    order: list[str]

    def find(self, code: str) -> PrimarySchemaAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySchemaAudit) -> None:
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

    def list(self) -> list[PrimarySchemaAudit]:
        out: list[PrimarySchemaAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schema_audit_store() -> PrimarySchemaAuditStore:
    return MemoryPrimarySchemaAuditStore(items={}, order=[])


@dataclass
class CachedPrimarySchemaAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySchemaAuditStore
    entries: dict[str, PrimarySchemaAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySchemaAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySchemaAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySchemaAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySchemaAudit]:
        return self.inner.list()


def new_cached_primary_schema_audit_store(
    inner: MemoryPrimarySchemaAuditStore,
    ttl: int,
    clock: Clock,
) -> PrimarySchemaAuditStore:
    return CachedPrimarySchemaAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySchemaAuditQuery:
    """Selects primary schema audits. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySchemaAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySchemaAudit]) -> list[PrimarySchemaAudit]:
        matched: list[PrimarySchemaAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schema_audits(
    store: PrimarySchemaAuditStore,
    query: PrimarySchemaAuditQuery,
) -> list[PrimarySchemaAudit]:
    return query.apply(store.list())


class PrimarySchemaAuditStep(Protocol):
    """One step of the primary schema audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaAudit, value: float) -> float: ...


@dataclass
class RoundingPrimarySchemaAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySchemaAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimarySchemaAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySchemaAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimarySchemaAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySchemaAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimarySchemaAuditEngine:
    """Runs the primary schema audit steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimarySchemaAudit) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[PrimarySchemaAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_schema_audit_engine() -> PrimarySchemaAuditEngine:
    return PrimarySchemaAuditEngine(
        steps=[RoundingPrimarySchemaAuditAdjuster(step=0.05), MinimumPrimarySchemaAuditAdjuster(minimum=0.7), PercentPrimarySchemaAuditAdjuster(percent=-1.5)],
        trace=[],
        floor=3.0,
        ceiling=55229.0,
    )


@dataclass
class PrimarySchemaAuditView:
    """How screens and exports show a primary schema audit."""

    code_text: str
    title: str
    drift: str
    amount_text: str
    floor_value: str
    owner_id: str
    dataset_id: str
    owner_team: str
    status_label: str


def to_primary_schema_audit_view(item: PrimarySchemaAudit) -> PrimarySchemaAuditView:
    return PrimarySchemaAuditView(
        code_text=item.code,
        title=truncate(item.title, 80),
        drift=format(item.drift, ".2f"),
        amount_text=format(item.amount, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        owner_id=item.owner_id,
        dataset_id=item.dataset_id,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_primary_schema_audit_views(items: list[PrimarySchemaAudit]) -> list[PrimarySchemaAuditView]:
    views: list[PrimarySchemaAuditView] = []
    for item in items:
        views.append(to_primary_schema_audit_view(item))
    return views


def sum_primary_schema_audit_view(view: PrimarySchemaAuditView) -> float:
    parsed_drift = float(view.drift)
    parsed_amount = float(view.amount_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_drift + parsed_amount + parsed_floor_value


@dataclass
class PrimarySchemaAuditReport:
    """Totals of primary schema audits by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_primary_schema_audit_report(
    title: str,
    items: list[PrimarySchemaAudit],
    clock: Clock,
) -> PrimarySchemaAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySchemaAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_schema_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_schema_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_lenient_topic_agreements_for_audit(items: list[LenientTopicAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_primary_schema_audits_from_agreement(items: list[LenientTopicAgreement]) -> list[PrimarySchemaAudit]:
    out: list[PrimarySchemaAudit] = []
    for item in items:
        derived = new_primary_schema_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_primary_schema_audit(item: PrimarySchemaAudit) -> float:
    return lenient_topic_agreement_weight(2, True)
