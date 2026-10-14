"""Query cost notices: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import (
    WarehouseCreditEntry,
    warehouse_credit_entry_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostNoticeStatus(StrEnum):
    """Where a query cost notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostNotice:
    """One query cost notice, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    job_id: str
    visible: bool
    dataset_id: str
    status: QueryCostNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostNoticeStatus) -> bool:
        match self.status:
            case QueryCostNoticeStatus.DRAFT:
                match next_:
                    case QueryCostNoticeStatus.CLOSED:
                        return True
                return False
            case QueryCostNoticeStatus.PENDING:
                return next_ == QueryCostNoticeStatus.CLOSED
            case QueryCostNoticeStatus.ACTIVE:
                match next_:
                    case QueryCostNoticeStatus.CLOSED:
                        return True
                return False
            case QueryCostNoticeStatus.SUSPENDED:
                return next_ == QueryCostNoticeStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost notice'} {self.code}"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> QueryCostNotice:
        return QueryCostNotice(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            job_id=self.job_id,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_notice(code: str, title: str) -> QueryCostNotice:
    """Starts a query cost notice in status draft."""
    return QueryCostNotice(
        code=code,
        title=title,
        minimum=0.0,
        job_id="",
        visible=False,
        dataset_id="",
        status=QueryCostNoticeStatus.DRAFT,
    )


class QueryCostNoticeRule(Protocol):
    """A rule a query cost notice must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostNotice) -> list[str]: ...


@dataclass
class QueryCostNoticeCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostNoticeAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: QueryCostNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is expired"]
        return []


@dataclass
class QueryCostNoticeTitleLengthRule:
    max_length: int

    def check(self, item: QueryCostNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostNoticeJobIdLengthRule:
    max_length: int

    def check(self, item: QueryCostNotice) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostNoticeValidator:
    """Runs every rule of a query cost notice."""

    rules: list[QueryCostNoticeRule]

    def validate(self, item: QueryCostNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_notice_validator() -> QueryCostNoticeValidator:
    return QueryCostNoticeValidator(
        rules=[QueryCostNoticeCodeLengthRule(max_length=1000), QueryCostNoticeAllowedDatasetIdRule(allowed=[]), QueryCostNoticeTitleLengthRule(max_length=16), QueryCostNoticeJobIdLengthRule(max_length=86400)],
    )


class QueryCostNoticeStore(Protocol):
    """Keeps query cost notices by code."""

    def find(self, code: str) -> QueryCostNotice | None: ...

    def save(self, item: QueryCostNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostNotice]: ...


@dataclass
class MemoryQueryCostNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostNotice]
    order: list[str]

    def find(self, code: str) -> QueryCostNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostNotice) -> None:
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

    def list(self) -> list[QueryCostNotice]:
        out: list[QueryCostNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_notice_store() -> QueryCostNoticeStore:
    return MemoryQueryCostNoticeStore(items={}, order=[])


@dataclass
class CachedQueryCostNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostNoticeStore
    entries: dict[str, QueryCostNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostNotice]:
        return self.inner.list()


def new_cached_query_cost_notice_store(
    inner: MemoryQueryCostNoticeStore,
    ttl: int,
    clock: Clock,
) -> QueryCostNoticeStore:
    return CachedQueryCostNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostNoticeQuery:
    """Selects query cost notices. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostNotice]) -> list[QueryCostNotice]:
        matched: list[QueryCostNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_notices(store: QueryCostNoticeStore, query: QueryCostNoticeQuery) -> list[QueryCostNotice]:
    return query.apply(store.list())


class QueryCostNoticeFactor(Protocol):
    """One step of the query cost notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostNotice, value: float) -> float: ...


@dataclass
class CapQueryCostNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQueryCostNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleQueryCostNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryCostNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentQueryCostNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostNoticeEngine:
    """Runs the query cost notice steps in order and keeps a trace of each."""

    steps: list[QueryCostNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_notice_engine() -> QueryCostNoticeEngine:
    return QueryCostNoticeEngine(
        steps=[CapQueryCostNoticeAdjuster(cap=11126.0), RoundingQueryCostNoticeAdjuster(step=5.0), TitleQueryCostNoticeAdjuster(factors={"online": 0.76, "central": 1.21}), PercentQueryCostNoticeAdjuster(percent=15.5)],
        trace=[],
        floor=1.4,
        ceiling=15004.2,
    )


@dataclass
class QueryCostNoticeReport:
    """Totals of query cost notices by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_query_cost_notice_report(title: str, items: list[QueryCostNotice], clock: Clock) -> QueryCostNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_query_cost_notice_code(code: str) -> str:
    """Puts a query cost notice code in its canonical QCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCN-"):
        return clean
    return f"QCN-{clean.replace(' ', '-')}"


def classify_query_cost_notice(score: float) -> str:
    """Names the band a query cost notice score falls in."""
    if score < 77.6:
        return "minimal"
    if score < 91.3:
        return "critical"
    return "watch"


def query_cost_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_warehouse_credit_entries_for_notice(items: list[WarehouseCreditEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_cost_notices_from_entry(items: list[WarehouseCreditEntry]) -> list[QueryCostNotice]:
    out: list[QueryCostNotice] = []
    for item in items:
        derived = new_query_cost_notice(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_query_cost_notice_extra(item: QueryCostNotice) -> float:
    return warehouse_credit_entry_weight(5, True)
