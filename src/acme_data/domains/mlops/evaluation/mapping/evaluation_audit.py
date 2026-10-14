"""Evaluation audits: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationAuditStatus(StrEnum):
    """Where a evaluation audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class EvaluationAudit:
    """One evaluation audit, with what the planners need to act on it."""

    code: str
    title: str
    owner_id: str
    drift: float
    cost: float
    segment: str
    column: str
    status: EvaluationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: EvaluationAuditStatus) -> bool:
        match self.status:
            case EvaluationAuditStatus.PROPOSED:
                match next_:
                    case EvaluationAuditStatus.APPROVED | EvaluationAuditStatus.REJECTED:
                        return True
                return False
            case EvaluationAuditStatus.APPROVED:
                return next_ == EvaluationAuditStatus.REJECTED
            case EvaluationAuditStatus.REJECTED:
                match next_:
                    case EvaluationAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(self.cost - self.drift, 2)

    def copy(self) -> EvaluationAudit:
        return EvaluationAudit(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            drift=self.drift,
            cost=self.cost,
            segment=self.segment,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_evaluation_audit(code: str, title: str) -> EvaluationAudit:
    """Starts a evaluation audit in status proposed."""
    return EvaluationAudit(
        code=code,
        title=title,
        owner_id="",
        drift=0.0,
        cost=0.0,
        segment="",
        column="",
        status=EvaluationAuditStatus.PROPOSED,
    )


class EvaluationAuditStore(Protocol):
    """Keeps evaluation audits by code."""

    def find(self, code: str) -> EvaluationAudit | None: ...

    def save(self, item: EvaluationAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationAudit]: ...


@dataclass
class MemoryEvaluationAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationAudit]
    order: list[str]

    def find(self, code: str) -> EvaluationAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationAudit) -> None:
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

    def list(self) -> list[EvaluationAudit]:
        out: list[EvaluationAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_audit_store() -> EvaluationAuditStore:
    return MemoryEvaluationAuditStore(items={}, order=[])


@dataclass
class CachedEvaluationAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationAuditStore
    entries: dict[str, EvaluationAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationAudit]:
        return self.inner.list()


def new_cached_evaluation_audit_store(
    inner: MemoryEvaluationAuditStore,
    ttl: int,
    clock: Clock,
) -> EvaluationAuditStore:
    return CachedEvaluationAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationAuditQuery:
    """Selects evaluation audits. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationAudit]) -> list[EvaluationAudit]:
        matched: list[EvaluationAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_audits(store: EvaluationAuditStore, query: EvaluationAuditQuery) -> list[EvaluationAudit]:
    return query.apply(store.list())


class EvaluationAuditStep(Protocol):
    """One step of the evaluation audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationAudit, value: float) -> float: ...


@dataclass
class SegmentEvaluationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: EvaluationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredEvaluationAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapEvaluationAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationAuditEngine:
    """Runs the evaluation audit steps in order and keeps a trace of each."""

    steps: list[EvaluationAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationAudit) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_audit_engine() -> EvaluationAuditEngine:
    return EvaluationAuditEngine(
        steps=[SegmentEvaluationAuditAdjuster(factors={"north": 1.31, "west": 1.06}), TieredEvaluationAuditAdjuster(bounds=[2152.0, 4234.0, 6112.0, 7565.0], rates=[0.95, 1.02, 1.12, 0.85]), CapEvaluationAuditAdjuster(cap=851.0)],
        trace=[],
        floor=3.5,
        ceiling=49135.7,
    )


@dataclass
class EvaluationAuditReport:
    """Totals of evaluation audits by segment."""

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


def build_evaluation_audit_report(title: str, items: list[EvaluationAudit], clock: Clock) -> EvaluationAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_evaluation_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_evaluation_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_evaluation_audit_code(code: str) -> str:
    """Puts a evaluation audit code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"
