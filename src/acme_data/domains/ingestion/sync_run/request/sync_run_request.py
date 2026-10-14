"""Sync run requests: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.budget.backfill_request import classify_backfill_request
from acme_data.domains.ingestion.backfill.budget.global_backfill_budget import GlobalBackfillBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunRequestStatus(StrEnum):
    """Where a sync run request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunRequest:
    """A sync run request as the sync run team keeps it."""

    code: str
    label: str
    approved: bool
    category: str
    locale: str
    margin: float
    status: SyncRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunRequestStatus) -> bool:
        match self.status:
            case SyncRunRequestStatus.OPEN:
                match next_:
                    case SyncRunRequestStatus.IN_REVIEW | SyncRunRequestStatus.ARCHIVED:
                        return True
                return False
            case SyncRunRequestStatus.IN_REVIEW:
                return next_ == SyncRunRequestStatus.RESOLVED
            case SyncRunRequestStatus.RESOLVED:
                return next_ == SyncRunRequestStatus.REOPENED
            case SyncRunRequestStatus.REOPENED:
                return next_ == SyncRunRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: SyncRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run request'} {self.code}"

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> SyncRunRequest:
        return SyncRunRequest(
            code=self.code,
            label=self.label,
            approved=self.approved,
            category=self.category,
            locale=self.locale,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_sync_run_request(code: str, label: str) -> SyncRunRequest:
    """Starts a sync run request in status open."""
    return SyncRunRequest(
        code=code,
        label=label,
        approved=False,
        category="",
        locale="",
        margin=0.0,
        status=SyncRunRequestStatus.OPEN,
    )


class SyncRunRequestRule(Protocol):
    """A rule a sync run request must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunRequest) -> list[str]: ...


@dataclass
class SyncRunRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SyncRunRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class SyncRunRequestLocaleLengthRule:
    max_length: int

    def check(self, item: SyncRunRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunRequestRequiredLabelRule:
    message: str

    def check(self, item: SyncRunRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunRequestMarginRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunRequest) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class SyncRunRequestCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunRequestValidator:
    """Runs every rule of a sync run request."""

    rules: list[SyncRunRequestRule]

    def validate(self, item: SyncRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_request_validator() -> SyncRunRequestValidator:
    return SyncRunRequestValidator(
        rules=[SyncRunRequestAllowedCodeRule(allowed=["strict", "lenient", "primary"]), SyncRunRequestLocaleLengthRule(max_length=64), SyncRunRequestRequiredLabelRule(message="sync run request needs an entry"), SyncRunRequestMarginRangeRule(min=5.9, max=2357.4), SyncRunRequestCodePrefixRule(prefix="Q")],
    )


class SyncRunRequestStore(Protocol):
    """Keeps sync run requests by code."""

    def find(self, code: str) -> SyncRunRequest | None: ...

    def save(self, item: SyncRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunRequest]: ...


@dataclass
class MemorySyncRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunRequest]
    order: list[str]

    def find(self, code: str) -> SyncRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunRequest) -> None:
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

    def list(self) -> list[SyncRunRequest]:
        out: list[SyncRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_request_store() -> SyncRunRequestStore:
    return MemorySyncRunRequestStore(items={}, order=[])


@dataclass
class CachedSyncRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunRequestStore
    entries: dict[str, SyncRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunRequest]:
        return self.inner.list()


def new_cached_sync_run_request_store(
    inner: MemorySyncRunRequestStore,
    ttl: int,
    clock: Clock,
) -> SyncRunRequestStore:
    return CachedSyncRunRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunRequestQuery:
    """Selects sync run requests. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunRequest]) -> list[SyncRunRequest]:
        matched: list[SyncRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_requests(store: SyncRunRequestStore, query: SyncRunRequestQuery) -> list[SyncRunRequest]:
    return query.apply(store.list())


class SyncRunRequestFactor(Protocol):
    """One step of the sync run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunRequest, value: float) -> float: ...


@dataclass
class CapSyncRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSyncRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSyncRunRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunRequestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: SyncRunRequest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CategorySyncRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SyncRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunRequestEngine:
    """Runs the sync run request steps in order and keeps a trace of each."""

    steps: list[SyncRunRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SyncRunRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_sync_run_request_engine() -> SyncRunRequestEngine:
    return SyncRunRequestEngine(
        steps=[CapSyncRunRequestAdjuster(cap=46620.0), MinimumSyncRunRequestAdjuster(minimum=29.4), RoundingSyncRunRequestAdjuster(step=0.1), SyncRunRequestMarginOffsetAdjuster(weight=0.17), CategorySyncRunRequestAdjuster(factors={"south": 0.88})],
        trace=[],
        floor=0.3,
        ceiling=31654.1,
    )


@dataclass
class SyncRunRequestReport:
    """Totals of sync run requests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_sync_run_request_report(title: str, items: list[SyncRunRequest], clock: Clock) -> SyncRunRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29910.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29910.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_sync_run_request_code(code: str) -> str:
    """Puts a sync run request code in its canonical SRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRR-"):
        return clean
    return f"SRR-{clean.replace(' ', '-')}"


def summarize_global_backfill_budgets_for_request(items: list[GlobalBackfillBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_sync_run_requests_from_budget(items: list[GlobalBackfillBudget]) -> list[SyncRunRequest]:
    out: list[SyncRunRequest] = []
    for item in items:
        derived = new_sync_run_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_sync_run_request(item: SyncRunRequest) -> str:
    return classify_backfill_request(item.measured_value())
