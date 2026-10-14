"""Query plan audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class QueryPlanAuditStatus(StrEnum):
    """Where a query plan audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryPlanAudit:
    """The record of a query plan audit and its current status."""

    code: str
    label: str
    capacity: int
    summary: str
    archived: bool
    duration_minutes: int
    status: QueryPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryPlanAuditStatus) -> bool:
        match self.status:
            case QueryPlanAuditStatus.PROPOSED:
                return next_ == QueryPlanAuditStatus.APPROVED
            case QueryPlanAuditStatus.APPROVED:
                return next_ == QueryPlanAuditStatus.REJECTED or next_ == QueryPlanAuditStatus.WITHDRAWN
            case QueryPlanAuditStatus.REJECTED:
                match next_:
                    case QueryPlanAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) * float(self.duration_minutes), 2)

    def copy(self) -> QueryPlanAudit:
        return QueryPlanAudit(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            summary=self.summary,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_audit(code: str, label: str) -> QueryPlanAudit:
    """Starts a query plan audit in status proposed."""
    return QueryPlanAudit(
        code=code,
        label=label,
        capacity=0,
        summary="",
        archived=False,
        duration_minutes=0,
        status=QueryPlanAuditStatus.PROPOSED,
    )


class QueryPlanAuditRule(Protocol):
    """A rule a query plan audit must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanAudit) -> list[str]: ...


@dataclass
class QueryPlanAuditRequiredSummaryRule:
    message: str

    def check(self, item: QueryPlanAudit) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanAuditRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanAuditLabelLengthRule:
    max_length: int

    def check(self, item: QueryPlanAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAuditAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: QueryPlanAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class QueryPlanAuditCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAuditValidator:
    """Runs every rule of a query plan audit."""

    rules: list[QueryPlanAuditRule]

    def validate(self, item: QueryPlanAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_audit_validator() -> QueryPlanAuditValidator:
    return QueryPlanAuditValidator(
        rules=[QueryPlanAuditRequiredSummaryRule(message="query plan audit needs a value"), QueryPlanAuditRequiredLabelRule(message="query plan audit needs this field"), QueryPlanAuditLabelLengthRule(max_length=1000), QueryPlanAuditAllowedSummaryRule(allowed=["seasonal", "global"]), QueryPlanAuditCodeLengthRule(max_length=64)],
    )


class QueryPlanAuditStore(Protocol):
    """Keeps query plan audits by code."""

    def find(self, code: str) -> QueryPlanAudit | None: ...

    def save(self, item: QueryPlanAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanAudit]: ...


@dataclass
class MemoryQueryPlanAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanAudit]
    order: list[str]

    def find(self, code: str) -> QueryPlanAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanAudit) -> None:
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

    def list(self) -> list[QueryPlanAudit]:
        out: list[QueryPlanAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_audit_store() -> QueryPlanAuditStore:
    return MemoryQueryPlanAuditStore(items={}, order=[])


@dataclass
class CachedQueryPlanAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanAuditStore
    entries: dict[str, QueryPlanAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanAudit]:
        return self.inner.list()


def new_cached_query_plan_audit_store(
    inner: MemoryQueryPlanAuditStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanAuditStore:
    return CachedQueryPlanAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanAuditQuery:
    """Selects query plan audits. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanAudit]) -> list[QueryPlanAudit]:
        matched: list[QueryPlanAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_audits(store: QueryPlanAuditStore, query: QueryPlanAuditQuery) -> list[QueryPlanAudit]:
    return query.apply(store.list())


class QueryPlanAuditFactor(Protocol):
    """One step of the query plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanAudit, value: float) -> float: ...


@dataclass
class PercentQueryPlanAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanAuditDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: QueryPlanAudit, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class QueryPlanAuditEngine:
    """Runs the query plan audit steps in order and keeps a trace of each."""

    steps: list[QueryPlanAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanAudit) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[QueryPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_audit_engine() -> QueryPlanAuditEngine:
    return QueryPlanAuditEngine(
        steps=[PercentQueryPlanAuditAdjuster(percent=15.0), MinimumQueryPlanAuditAdjuster(minimum=20.6), QueryPlanAuditDurationMinutesOffsetAdjuster(weight=1.58)],
        trace=[],
        floor=4.0,
        ceiling=19803.5,
    )


@dataclass
class QueryPlanAuditView:
    """How screens and exports show a query plan audit."""

    code_text: str
    label: str
    capacity: str
    summary: str
    archived: str
    duration_minutes_text: str
    status_label: str


def to_query_plan_audit_view(item: QueryPlanAudit) -> QueryPlanAuditView:
    return QueryPlanAuditView(
        code_text=truncate(item.code, 80),
        label=item.label,
        capacity=str(item.capacity),
        summary=item.summary,
        archived=f"{item.archived}",
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_audit_views(items: list[QueryPlanAudit]) -> list[QueryPlanAuditView]:
    views: list[QueryPlanAuditView] = []
    for item in items:
        views.append(to_query_plan_audit_view(item))
    return views


def sum_query_plan_audit_view(view: QueryPlanAuditView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_capacity) + float(parsed_duration_minutes)


@dataclass
class QueryPlanAuditDesk:
    """Moves query plan audits through their life cycle and keeps a journal of what it did."""

    store: QueryPlanAuditStore
    validator: QueryPlanAuditValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanAuditStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanAuditStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan audit {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_audit_desk(store: QueryPlanAuditStore, clock: Clock) -> QueryPlanAuditDesk:
    return QueryPlanAuditDesk(
        store=store,
        validator=default_query_plan_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_audit_engine(),
    )


def query_plan_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_query_plan_audit_code(code: str) -> str:
    """Puts a query plan audit code in its canonical QPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPA-"):
        return clean
    return f"QPA-{clean.replace(' ', '-')}"
