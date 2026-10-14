"""Pending query plan audits: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.budget.fallback_view_budget import (
    FallbackViewBudget,
    fallback_view_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingQueryPlanAuditStatus(StrEnum):
    """Where a pending query plan audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingQueryPlanAudit:
    """The record of a pending query plan audit and its current status."""

    code: str
    label: str
    segment: str
    score: float
    ceiling: float
    margin: float
    revision: int
    model_id: str
    category: str
    status: PendingQueryPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanAuditStatus) -> bool:
        match self.status:
            case PendingQueryPlanAuditStatus.REQUESTED:
                match next_:
                    case PendingQueryPlanAuditStatus.REVOKED:
                        return True
                return False
            case PendingQueryPlanAuditStatus.GRANTED:
                return next_ == PendingQueryPlanAuditStatus.REVOKED or next_ == PendingQueryPlanAuditStatus.EXPIRED
            case PendingQueryPlanAuditStatus.REVOKED:
                return next_ == PendingQueryPlanAuditStatus.EXPIRED
        return False

    def move_to(self, next_: PendingQueryPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(self.margin + self.score, 2)

    def copy(self) -> PendingQueryPlanAudit:
        return PendingQueryPlanAudit(
            code=self.code,
            label=self.label,
            segment=self.segment,
            score=self.score,
            ceiling=self.ceiling,
            margin=self.margin,
            revision=self.revision,
            model_id=self.model_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_query_plan_audit(code: str, label: str) -> PendingQueryPlanAudit:
    """Starts a pending query plan audit in status requested."""
    return PendingQueryPlanAudit(
        code=code,
        label=label,
        segment="",
        score=0.0,
        ceiling=0.0,
        margin=0.0,
        revision=0,
        model_id="",
        category="",
        status=PendingQueryPlanAuditStatus.REQUESTED,
    )


class PendingQueryPlanAuditStore(Protocol):
    """Keeps pending query plan audits by code."""

    def find(self, code: str) -> PendingQueryPlanAudit | None: ...

    def save(self, item: PendingQueryPlanAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanAudit]: ...


@dataclass
class MemoryPendingQueryPlanAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanAudit]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanAudit) -> None:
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

    def list(self) -> list[PendingQueryPlanAudit]:
        out: list[PendingQueryPlanAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_audit_store() -> PendingQueryPlanAuditStore:
    return MemoryPendingQueryPlanAuditStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanAuditStore
    entries: dict[str, PendingQueryPlanAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanAudit]:
        return self.inner.list()


def new_cached_pending_query_plan_audit_store(
    inner: MemoryPendingQueryPlanAuditStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanAuditStore:
    return CachedPendingQueryPlanAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanAuditQuery:
    """Selects pending query plan audits. Empty fields match all."""

    segment: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanAudit]) -> list[PendingQueryPlanAudit]:
        matched: list[PendingQueryPlanAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_audits(
    store: PendingQueryPlanAuditStore,
    query: PendingQueryPlanAuditQuery,
) -> list[PendingQueryPlanAudit]:
    return query.apply(store.list())


class PendingQueryPlanAuditModifier(Protocol):
    """One step of the pending query plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float: ...


@dataclass
class MinimumPendingQueryPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPendingQueryPlanAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingQueryPlanAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQueryPlanAuditCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class PercentPendingQueryPlanAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQueryPlanAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQueryPlanAuditEngine:
    """Runs the pending query plan audit steps in order and keeps a trace of each."""

    steps: list[PendingQueryPlanAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingQueryPlanAudit) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQueryPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_query_plan_audit_engine(flags: Registry) -> PendingQueryPlanAuditEngine:
    return PendingQueryPlanAuditEngine(
        steps=[MinimumPendingQueryPlanAuditAdjuster(minimum=20.7), RoundingPendingQueryPlanAuditAdjuster(step=5.0), FlaggedPendingQueryPlanAuditAdjuster(flags=flags, flag="pending-query-plan-audit-adaptive", percent=-7.2), PendingQueryPlanAuditCeilingOffsetAdjuster(weight=0.47), PercentPendingQueryPlanAuditAdjuster(percent=-15.5)],
        trace=[],
        floor=2.3,
        ceiling=26748.4,
    )


@dataclass
class PendingQueryPlanAuditView:
    """How screens and exports show a pending query plan audit."""

    code: str
    label_text: str
    segment_text: str
    score_text: str
    ceiling: str
    margin: str
    revision_text: str
    model_id_text: str
    category: str
    status_label: str


def to_pending_query_plan_audit_view(item: PendingQueryPlanAudit) -> PendingQueryPlanAuditView:
    return PendingQueryPlanAuditView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 40),
        segment_text=item.segment,
        score_text=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        margin=format(item.margin, ".2f"),
        revision_text=str(item.revision),
        model_id_text=item.model_id,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_plan_audit_views(items: list[PendingQueryPlanAudit]) -> list[PendingQueryPlanAuditView]:
    views: list[PendingQueryPlanAuditView] = []
    for item in items:
        views.append(to_pending_query_plan_audit_view(item))
    return views


def sum_pending_query_plan_audit_view(view: PendingQueryPlanAuditView) -> float:
    parsed_score = float(view.score_text)
    parsed_ceiling = float(view.ceiling)
    parsed_margin = float(view.margin)
    return parsed_score + parsed_ceiling + parsed_margin


@dataclass
class PendingQueryPlanAuditReport:
    """Totals of pending query plan audits by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_pending_query_plan_audit_report(
    title: str,
    items: list[PendingQueryPlanAudit],
    clock: Clock,
) -> PendingQueryPlanAuditReport:
    groups: dict[str, list[PendingQueryPlanAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingQueryPlanAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return PendingQueryPlanAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_query_plan_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def pending_query_plan_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_fallback_view_budgets_for_audit(items: list[FallbackViewBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_query_plan_audits_from_budget(items: list[FallbackViewBudget]) -> list[PendingQueryPlanAudit]:
    out: list[PendingQueryPlanAudit] = []
    for item in items:
        derived = new_pending_query_plan_audit(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_pending_query_plan_audit(item: PendingQueryPlanAudit) -> str:
    return fallback_view_budget_bucket(item.net_value())
