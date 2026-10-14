"""Manual consumer lag metrics: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualConsumerLagMetricStatus(StrEnum):
    """Where a manual consumer lag metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualConsumerLagMetric:
    """The record of a manual consumer lag metric and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    row_count: int
    currency: str
    partition: str
    accuracy: float
    model_id: str
    owner_team: str
    created_at: int
    status: ManualConsumerLagMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagMetricStatus) -> bool:
        match self.status:
            case ManualConsumerLagMetricStatus.DRAFT:
                match next_:
                    case ManualConsumerLagMetricStatus.ACTIVE:
                        return True
                return False
            case ManualConsumerLagMetricStatus.PENDING:
                match next_:
                    case ManualConsumerLagMetricStatus.CLOSED:
                        return True
                return False
            case ManualConsumerLagMetricStatus.ACTIVE:
                return next_ == ManualConsumerLagMetricStatus.CLOSED
            case ManualConsumerLagMetricStatus.SUSPENDED:
                match next_:
                    case ManualConsumerLagMetricStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsumerLagMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.created_at) * self.accuracy, 2)

    def copy(self) -> ManualConsumerLagMetric:
        return ManualConsumerLagMetric(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            row_count=self.row_count,
            currency=self.currency,
            partition=self.partition,
            accuracy=self.accuracy,
            model_id=self.model_id,
            owner_team=self.owner_team,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_consumer_lag_metric(code: str, label: str) -> ManualConsumerLagMetric:
    """Starts a manual consumer lag metric in status draft."""
    return ManualConsumerLagMetric(
        code=code,
        label=label,
        attributes={},
        row_count=0,
        currency="",
        partition="",
        accuracy=0.0,
        model_id="",
        owner_team="",
        created_at=0,
        status=ManualConsumerLagMetricStatus.DRAFT,
    )


class ManualConsumerLagMetricRule(Protocol):
    """A rule a manual consumer lag metric must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagMetric) -> list[str]: ...


@dataclass
class ManualConsumerLagMetricRequiredCodeRule:
    message: str

    def check(self, item: ManualConsumerLagMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagMetricCurrencyLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagMetric) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagMetricRequiredPartitionRule:
    message: str

    def check(self, item: ManualConsumerLagMetric) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagMetricRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsumerLagMetric) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ManualConsumerLagMetricValidator:
    """Runs every rule of a manual consumer lag metric."""

    rules: list[ManualConsumerLagMetricRule]

    def validate(self, item: ManualConsumerLagMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualConsumerLagMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_metric_validator() -> ManualConsumerLagMetricValidator:
    return ManualConsumerLagMetricValidator(
        rules=[ManualConsumerLagMetricRequiredCodeRule(message="manual consumer lag metric needs a value"), ManualConsumerLagMetricCurrencyLengthRule(max_length=255), ManualConsumerLagMetricRequiredPartitionRule(message="manual consumer lag metric needs this field"), ManualConsumerLagMetricRowCountRangeRule(min=120, max=86400)],
    )


class ManualConsumerLagMetricStore(Protocol):
    """Keeps manual consumer lag metrics by code."""

    def find(self, code: str) -> ManualConsumerLagMetric | None: ...

    def save(self, item: ManualConsumerLagMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagMetric]: ...


@dataclass
class MemoryManualConsumerLagMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagMetric]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagMetric) -> None:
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

    def list(self) -> list[ManualConsumerLagMetric]:
        out: list[ManualConsumerLagMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_metric_store() -> ManualConsumerLagMetricStore:
    return MemoryManualConsumerLagMetricStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagMetricStore
    entries: dict[str, ManualConsumerLagMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagMetric]:
        return self.inner.list()


def new_cached_manual_consumer_lag_metric_store(
    inner: MemoryManualConsumerLagMetricStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagMetricStore:
    return CachedManualConsumerLagMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagMetricQuery:
    """Selects manual consumer lag metrics. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagMetric]) -> list[ManualConsumerLagMetric]:
        matched: list[ManualConsumerLagMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_metrics(
    store: ManualConsumerLagMetricStore,
    query: ManualConsumerLagMetricQuery,
) -> list[ManualConsumerLagMetric]:
    return query.apply(store.list())


@dataclass
class ManualConsumerLagMetricView:
    """How screens and exports show a manual consumer lag metric."""

    code_text: str
    label: str
    row_count: str
    currency_text: str
    partition_text: str
    accuracy: str
    model_id_text: str
    owner_team: str
    created_at: str
    status_label: str


def to_manual_consumer_lag_metric_view(item: ManualConsumerLagMetric) -> ManualConsumerLagMetricView:
    return ManualConsumerLagMetricView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 40),
        row_count=str(item.row_count),
        currency_text=item.currency,
        partition_text=item.partition,
        accuracy=format(item.accuracy, ".2f"),
        model_id_text=item.model_id,
        owner_team=item.owner_team,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_consumer_lag_metric_views(items: list[ManualConsumerLagMetric]) -> list[ManualConsumerLagMetricView]:
    views: list[ManualConsumerLagMetricView] = []
    for item in items:
        views.append(to_manual_consumer_lag_metric_view(item))
    return views


def sum_manual_consumer_lag_metric_view(view: ManualConsumerLagMetricView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at)
    return float(parsed_row_count) + parsed_accuracy + float(parsed_created_at)


@dataclass
class ManualConsumerLagMetricReport:
    """Totals of manual consumer lag metrics by owner team."""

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


def build_manual_consumer_lag_metric_report(
    title: str,
    items: list[ManualConsumerLagMetric],
    clock: Clock,
) -> ManualConsumerLagMetricReport:
    groups: dict[str, list[ManualConsumerLagMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConsumerLagMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ManualConsumerLagMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConsumerLagMetricWorkflow:
    """Moves manual consumer lag metrics through their life cycle and keeps a journal of what it did."""

    store: ManualConsumerLagMetricStore
    validator: ManualConsumerLagMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsumerLagMetricStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsumerLagMetricStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_consumer_lag_metric_workflow(
    store: ManualConsumerLagMetricStore,
    clock: Clock,
) -> ManualConsumerLagMetricWorkflow:
    return ManualConsumerLagMetricWorkflow(
        store=store,
        validator=default_manual_consumer_lag_metric_validator(),
        clock=clock,
        journal=[],
    )


def manual_consumer_lag_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_manual_consumer_lag_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_consumer_lag_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def manual_consumer_lag_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
