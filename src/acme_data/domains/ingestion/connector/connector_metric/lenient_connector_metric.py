"""Lenient connector metrics: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.schedule.adaptive_cursor_variance import adaptive_cursor_variance_bucket
from acme_data.domains.ingestion.cursor.schedule.cursor_schedule import CursorSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientConnectorMetricStatus(StrEnum):
    """Where a lenient connector metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientConnectorMetric:
    """A lenient connector metric. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    title: str
    notes: str
    bytes_scanned: int
    amount: float
    revision: int
    locale: str
    status: LenientConnectorMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorMetricStatus) -> bool:
        match self.status:
            case LenientConnectorMetricStatus.PROPOSED:
                return next_ == LenientConnectorMetricStatus.APPROVED or next_ == LenientConnectorMetricStatus.REJECTED
            case LenientConnectorMetricStatus.APPROVED:
                match next_:
                    case LenientConnectorMetricStatus.REJECTED:
                        return True
                return False
            case LenientConnectorMetricStatus.REJECTED:
                return next_ == LenientConnectorMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientConnectorMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'lenient connector metric'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.bytes_scanned) - self.cost, 2)

    def copy(self) -> LenientConnectorMetric:
        return LenientConnectorMetric(
            code=self.code,
            name=self.name,
            cost=self.cost,
            title=self.title,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            amount=self.amount,
            revision=self.revision,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_connector_metric(code: str, name: str) -> LenientConnectorMetric:
    """Starts a lenient connector metric in status proposed."""
    return LenientConnectorMetric(
        code=code,
        name=name,
        cost=0.0,
        title="",
        notes="",
        bytes_scanned=0,
        amount=0.0,
        revision=0,
        locale="",
        status=LenientConnectorMetricStatus.PROPOSED,
    )


class LenientConnectorMetricRule(Protocol):
    """A rule a lenient connector metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorMetric) -> list[str]: ...


@dataclass
class LenientConnectorMetricBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LenientConnectorMetric) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LenientConnectorMetricRequiredTitleRule:
    message: str

    def check(self, item: LenientConnectorMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorMetricRequiredCodeRule:
    message: str

    def check(self, item: LenientConnectorMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorMetricValidator:
    """Runs every rule of a lenient connector metric."""

    rules: list[LenientConnectorMetricRule]

    def validate(self, item: LenientConnectorMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientConnectorMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_metric_validator() -> LenientConnectorMetricValidator:
    return LenientConnectorMetricValidator(
        rules=[LenientConnectorMetricBytesScannedRangeRule(min=80, max=86400), LenientConnectorMetricRequiredTitleRule(message="lenient connector metric needs this field"), LenientConnectorMetricRequiredCodeRule(message="lenient connector metric needs this field")],
    )


class LenientConnectorMetricStore(Protocol):
    """Keeps lenient connector metrics by code."""

    def find(self, code: str) -> LenientConnectorMetric | None: ...

    def save(self, item: LenientConnectorMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConnectorMetric]: ...


@dataclass
class MemoryLenientConnectorMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConnectorMetric]
    order: list[str]

    def find(self, code: str) -> LenientConnectorMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConnectorMetric) -> None:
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

    def list(self) -> list[LenientConnectorMetric]:
        out: list[LenientConnectorMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_connector_metric_store() -> LenientConnectorMetricStore:
    return MemoryLenientConnectorMetricStore(items={}, order=[])


@dataclass
class CachedLenientConnectorMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConnectorMetricStore
    entries: dict[str, LenientConnectorMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConnectorMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConnectorMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConnectorMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConnectorMetric]:
        return self.inner.list()


def new_cached_lenient_connector_metric_store(
    inner: MemoryLenientConnectorMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientConnectorMetricStore:
    return CachedLenientConnectorMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConnectorMetricQuery:
    """Selects lenient connector metrics. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConnectorMetric) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConnectorMetric]) -> list[LenientConnectorMetric]:
        matched: list[LenientConnectorMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_connector_metrics(
    store: LenientConnectorMetricStore,
    query: LenientConnectorMetricQuery,
) -> list[LenientConnectorMetric]:
    return query.apply(store.list())


@dataclass
class LenientConnectorMetricReport:
    """Totals of lenient connector metrics by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_lenient_connector_metric_report(
    title: str,
    items: list[LenientConnectorMetric],
    clock: Clock,
) -> LenientConnectorMetricReport:
    groups: dict[str, list[LenientConnectorMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConnectorMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return LenientConnectorMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientConnectorMetricDesk:
    """Moves lenient connector metrics through their life cycle and keeps a journal of what it did."""

    store: LenientConnectorMetricStore
    validator: LenientConnectorMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientConnectorMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientConnectorMetricStatus.WITHDRAWN)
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


def new_lenient_connector_metric_desk(
    store: LenientConnectorMetricStore,
    clock: Clock,
) -> LenientConnectorMetricDesk:
    return LenientConnectorMetricDesk(
        store=store,
        validator=default_lenient_connector_metric_validator(),
        clock=clock,
        journal=[],
    )


def lenient_connector_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def lenient_connector_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cursor_schedules_for_metric(items: list[CursorSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_connector_metrics_from_schedule(items: list[CursorSchedule]) -> list[LenientConnectorMetric]:
    out: list[LenientConnectorMetric] = []
    for item in items:
        derived = new_lenient_connector_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_lenient_connector_metric(item: LenientConnectorMetric) -> str:
    return adaptive_cursor_variance_bucket(item.effective_total())
