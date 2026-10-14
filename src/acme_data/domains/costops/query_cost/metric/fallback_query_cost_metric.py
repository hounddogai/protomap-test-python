"""Fallback query cost metrics: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQueryCostMetricStatus(StrEnum):
    """Where a fallback query cost metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackQueryCostMetric:
    """A fallback query cost metric as the query cost team keeps it."""

    code: str
    title: str
    column: str
    checksum: str
    attributes: dict[str, str]
    reviewer: str
    bytes_scanned: int
    status: FallbackQueryCostMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostMetricStatus) -> bool:
        match self.status:
            case FallbackQueryCostMetricStatus.PROPOSED:
                return next_ == FallbackQueryCostMetricStatus.APPROVED
            case FallbackQueryCostMetricStatus.APPROVED:
                return next_ == FallbackQueryCostMetricStatus.WITHDRAWN
            case FallbackQueryCostMetricStatus.REJECTED:
                match next_:
                    case FallbackQueryCostMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryCostMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> FallbackQueryCostMetric:
        return FallbackQueryCostMetric(
            code=self.code,
            title=self.title,
            column=self.column,
            checksum=self.checksum,
            attributes=self.attributes,
            reviewer=self.reviewer,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_query_cost_metric(code: str, title: str) -> FallbackQueryCostMetric:
    """Starts a fallback query cost metric in status proposed."""
    return FallbackQueryCostMetric(
        code=code,
        title=title,
        column="",
        checksum="",
        attributes={},
        reviewer="",
        bytes_scanned=0,
        status=FallbackQueryCostMetricStatus.PROPOSED,
    )


class FallbackQueryCostMetricRule(Protocol):
    """A rule a fallback query cost metric must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostMetric) -> list[str]: ...


@dataclass
class FallbackQueryCostMetricAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: FallbackQueryCostMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is duplicated"]
        return []


@dataclass
class FallbackQueryCostMetricChecksumLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostMetric) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostMetricRequiredCodeRule:
    message: str

    def check(self, item: FallbackQueryCostMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostMetricRequiredColumnRule:
    message: str

    def check(self, item: FallbackQueryCostMetric) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQueryCostMetricCodeLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostMetricValidator:
    """Runs every rule of a fallback query cost metric."""

    rules: list[FallbackQueryCostMetricRule]

    def validate(self, item: FallbackQueryCostMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryCostMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_metric_validator() -> FallbackQueryCostMetricValidator:
    return FallbackQueryCostMetricValidator(
        rules=[FallbackQueryCostMetricAllowedChecksumRule(allowed=["lenient", "fallback"]), FallbackQueryCostMetricChecksumLengthRule(max_length=64), FallbackQueryCostMetricRequiredCodeRule(message="fallback query cost metric needs an entry"), FallbackQueryCostMetricRequiredColumnRule(message="fallback query cost metric needs a value"), FallbackQueryCostMetricCodeLengthRule(max_length=64)],
    )


class FallbackQueryCostMetricStore(Protocol):
    """Keeps fallback query cost metrics by code."""

    def find(self, code: str) -> FallbackQueryCostMetric | None: ...

    def save(self, item: FallbackQueryCostMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostMetric]: ...


@dataclass
class MemoryFallbackQueryCostMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostMetric]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostMetric) -> None:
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

    def list(self) -> list[FallbackQueryCostMetric]:
        out: list[FallbackQueryCostMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_metric_store() -> FallbackQueryCostMetricStore:
    return MemoryFallbackQueryCostMetricStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostMetricStore
    entries: dict[str, FallbackQueryCostMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostMetric]:
        return self.inner.list()


def new_cached_fallback_query_cost_metric_store(
    inner: MemoryFallbackQueryCostMetricStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostMetricStore:
    return CachedFallbackQueryCostMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostMetricQuery:
    """Selects fallback query cost metrics. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostMetric]) -> list[FallbackQueryCostMetric]:
        matched: list[FallbackQueryCostMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_metrics(
    store: FallbackQueryCostMetricStore,
    query: FallbackQueryCostMetricQuery,
) -> list[FallbackQueryCostMetric]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostMetricReport:
    """Totals of fallback query cost metrics by title."""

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


def build_fallback_query_cost_metric_report(
    title: str,
    items: list[FallbackQueryCostMetric],
    clock: Clock,
) -> FallbackQueryCostMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackQueryCostMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQueryCostMetricManager:
    """Moves fallback query cost metrics through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostMetricStore
    validator: FallbackQueryCostMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_fallback_query_cost_metric_manager(
    store: FallbackQueryCostMetricStore,
    clock: Clock,
) -> FallbackQueryCostMetricManager:
    return FallbackQueryCostMetricManager(
        store=store,
        validator=default_fallback_query_cost_metric_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_cost_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def fallback_query_cost_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def fallback_query_cost_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88412.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88412.0:
            break
        spent += amount
        accepted += 1
    return accepted
