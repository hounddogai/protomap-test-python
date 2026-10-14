"""Batched connector ledgers: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedConnectorLedgerStatus(StrEnum):
    """Where a batched connector ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedConnectorLedger:
    """One batched connector ledger, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    grace_days: int
    retries: int
    drift: float
    version: int
    sequence: int
    timezone: str
    null_ratio: float
    status: BatchedConnectorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConnectorLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedConnectorLedgerStatus) -> bool:
        match self.status:
            case BatchedConnectorLedgerStatus.DRAFT:
                return next_ == BatchedConnectorLedgerStatus.ACTIVE or next_ == BatchedConnectorLedgerStatus.SUSPENDED
            case BatchedConnectorLedgerStatus.PENDING:
                match next_:
                    case BatchedConnectorLedgerStatus.SUSPENDED | BatchedConnectorLedgerStatus.CLOSED:
                        return True
                return False
            case BatchedConnectorLedgerStatus.ACTIVE:
                return next_ == BatchedConnectorLedgerStatus.SUSPENDED or next_ == BatchedConnectorLedgerStatus.CLOSED
            case BatchedConnectorLedgerStatus.SUSPENDED:
                match next_:
                    case BatchedConnectorLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedConnectorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched connector ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.version) - float(self.sequence), 2)

    def copy(self) -> BatchedConnectorLedger:
        return BatchedConnectorLedger(
            code=self.code,
            title=self.title,
            notes=self.notes,
            grace_days=self.grace_days,
            retries=self.retries,
            drift=self.drift,
            version=self.version,
            sequence=self.sequence,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_connector_ledger(code: str, title: str) -> BatchedConnectorLedger:
    """Starts a batched connector ledger in status draft."""
    return BatchedConnectorLedger(
        code=code,
        title=title,
        notes="",
        grace_days=0,
        retries=0,
        drift=0.0,
        version=0,
        sequence=0,
        timezone="",
        null_ratio=0.0,
        status=BatchedConnectorLedgerStatus.DRAFT,
    )


class BatchedConnectorLedgerRule(Protocol):
    """A rule a batched connector ledger must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConnectorLedger) -> list[str]: ...


@dataclass
class BatchedConnectorLedgerRequiredCodeRule:
    message: str

    def check(self, item: BatchedConnectorLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConnectorLedgerTimezoneLengthRule:
    max_length: int

    def check(self, item: BatchedConnectorLedger) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConnectorLedgerGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedConnectorLedger) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedConnectorLedgerValidator:
    """Runs every rule of a batched connector ledger."""

    rules: list[BatchedConnectorLedgerRule]

    def validate(self, item: BatchedConnectorLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedConnectorLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConnectorLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_connector_ledger_validator() -> BatchedConnectorLedgerValidator:
    return BatchedConnectorLedgerValidator(
        rules=[BatchedConnectorLedgerRequiredCodeRule(message="batched connector ledger needs an entry"), BatchedConnectorLedgerTimezoneLengthRule(max_length=120), BatchedConnectorLedgerGraceDaysRangeRule(min=80, max=80)],
    )


class BatchedConnectorLedgerStore(Protocol):
    """Keeps batched connector ledgers by code."""

    def find(self, code: str) -> BatchedConnectorLedger | None: ...

    def save(self, item: BatchedConnectorLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedConnectorLedger]: ...


@dataclass
class MemoryBatchedConnectorLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedConnectorLedger]
    order: list[str]

    def find(self, code: str) -> BatchedConnectorLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedConnectorLedger) -> None:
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

    def list(self) -> list[BatchedConnectorLedger]:
        out: list[BatchedConnectorLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_connector_ledger_store() -> BatchedConnectorLedgerStore:
    return MemoryBatchedConnectorLedgerStore(items={}, order=[])


@dataclass
class CachedBatchedConnectorLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedConnectorLedgerStore
    entries: dict[str, BatchedConnectorLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedConnectorLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedConnectorLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedConnectorLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedConnectorLedger]:
        return self.inner.list()


def new_cached_batched_connector_ledger_store(
    inner: MemoryBatchedConnectorLedgerStore,
    ttl: int,
    clock: Clock,
) -> BatchedConnectorLedgerStore:
    return CachedBatchedConnectorLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedConnectorLedgerQuery:
    """Selects batched connector ledgers. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedConnectorLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedConnectorLedger]) -> list[BatchedConnectorLedger]:
        matched: list[BatchedConnectorLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_connector_ledgers(
    store: BatchedConnectorLedgerStore,
    query: BatchedConnectorLedgerQuery,
) -> list[BatchedConnectorLedger]:
    return query.apply(store.list())


class BatchedConnectorLedgerStep(Protocol):
    """One step of the batched connector ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConnectorLedger, value: float) -> float: ...


@dataclass
class MinimumBatchedConnectorLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedConnectorLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedConnectorLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedConnectorLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedConnectorLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedConnectorLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleBatchedConnectorLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedConnectorLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedConnectorLedgerEngine:
    """Runs the batched connector ledger steps in order and keeps a trace of each."""

    steps: list[BatchedConnectorLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedConnectorLedger) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[BatchedConnectorLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_connector_ledger_engine(flags: Registry) -> BatchedConnectorLedgerEngine:
    return BatchedConnectorLedgerEngine(
        steps=[MinimumBatchedConnectorLedgerAdjuster(minimum=37.7), CapBatchedConnectorLedgerAdjuster(cap=35009.0), FlaggedBatchedConnectorLedgerAdjuster(flags=flags, flag="batched-connector-ledger-legacy", percent=-4.5), TitleBatchedConnectorLedgerAdjuster(factors={"east": 0.74, "south": 1.14})],
        trace=[],
        floor=4.4,
        ceiling=41494.7,
    )


@dataclass
class BatchedConnectorLedgerView:
    """How screens and exports show a batched connector ledger."""

    code: str
    title_text: str
    notes: str
    grace_days: str
    retries: str
    drift: str
    version: str
    sequence: str
    timezone: str
    null_ratio: str
    status_label: str


def to_batched_connector_ledger_view(item: BatchedConnectorLedger) -> BatchedConnectorLedgerView:
    return BatchedConnectorLedgerView(
        code=item.code,
        title_text=item.title,
        notes=item.notes,
        grace_days=str(item.grace_days),
        retries=str(item.retries),
        drift=format(item.drift, ".2f"),
        version=str(item.version),
        sequence=str(item.sequence),
        timezone=truncate(item.timezone, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_connector_ledger_views(items: list[BatchedConnectorLedger]) -> list[BatchedConnectorLedgerView]:
    views: list[BatchedConnectorLedgerView] = []
    for item in items:
        views.append(to_batched_connector_ledger_view(item))
    return views


def sum_batched_connector_ledger_view(view: BatchedConnectorLedgerView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_retries = int(view.retries)
    parsed_drift = float(view.drift)
    return float(parsed_grace_days) + float(parsed_retries) + parsed_drift


@dataclass
class BatchedConnectorLedgerReport:
    """Totals of batched connector ledgers by title."""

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


def build_batched_connector_ledger_report(
    title: str,
    items: list[BatchedConnectorLedger],
    clock: Clock,
) -> BatchedConnectorLedgerReport:
    groups: dict[str, list[BatchedConnectorLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedConnectorLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return BatchedConnectorLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_connector_ledger(score: float) -> str:
    """Names the band a batched connector ledger score falls in."""
    if score < 4.9:
        return "watch"
    if score < 45.4:
        return "medium"
    if score < 54.8:
        return "minimal"
    return "elevated"


def batched_connector_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
