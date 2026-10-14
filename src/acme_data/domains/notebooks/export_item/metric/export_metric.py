"""Export metrics: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.policy.seasonal_snapshot_proposal import SeasonalSnapshotProposal
from acme_data.domains.notebooks.snapshot.policy.snapshot_policy import normalize_snapshot_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportMetricStatus(StrEnum):
    """Where a export metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExportMetric:
    """One export metric, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    rate: float
    attempts: int
    model_id: str
    created_at: int
    batch_size: int
    version: int
    window_days: int
    discount: float
    status: ExportMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExportMetricStatus) -> bool:
        match self.status:
            case ExportMetricStatus.NEW:
                return next_ == ExportMetricStatus.DONE
            case ExportMetricStatus.QUEUED:
                match next_:
                    case ExportMetricStatus.FAILED:
                        return True
                return False
            case ExportMetricStatus.RUNNING:
                match next_:
                    case ExportMetricStatus.DONE | ExportMetricStatus.FAILED:
                        return True
                return False
            case ExportMetricStatus.DONE:
                return next_ == ExportMetricStatus.FAILED
        return False

    def move_to(self, next_: ExportMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.discount - float(self.batch_size), 2)

    def copy(self) -> ExportMetric:
        return ExportMetric(
            code=self.code,
            title=self.title,
            visible=self.visible,
            rate=self.rate,
            attempts=self.attempts,
            model_id=self.model_id,
            created_at=self.created_at,
            batch_size=self.batch_size,
            version=self.version,
            window_days=self.window_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_export_metric(code: str, title: str) -> ExportMetric:
    """Starts a export metric in status new."""
    return ExportMetric(
        code=code,
        title=title,
        visible=False,
        rate=0.0,
        attempts=0,
        model_id="",
        created_at=0,
        batch_size=0,
        version=0,
        window_days=0,
        discount=0.0,
        status=ExportMetricStatus.NEW,
    )


class ExportMetricRule(Protocol):
    """A rule a export metric must pass. Check returns its problems, or none."""

    def check(self, item: ExportMetric) -> list[str]: ...


@dataclass
class ExportMetricTitleLengthRule:
    max_length: int

    def check(self, item: ExportMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: ExportMetric) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportMetricAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ExportMetric) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportMetricCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportMetric) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportMetricBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ExportMetric) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportMetricValidator:
    """Runs every rule of a export metric."""

    rules: list[ExportMetricRule]

    def validate(self, item: ExportMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_metric_validator() -> ExportMetricValidator:
    return ExportMetricValidator(
        rules=[ExportMetricTitleLengthRule(max_length=32), ExportMetricRateRangeRule(min=1.1, max=4864.1), ExportMetricAttemptsRangeRule(min=32, max=1000), ExportMetricCreatedAtRangeRule(min=64, max=86400), ExportMetricBatchSizeRangeRule(min=64, max=86400)],
    )


class ExportMetricStore(Protocol):
    """Keeps export metrics by code."""

    def find(self, code: str) -> ExportMetric | None: ...

    def save(self, item: ExportMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportMetric]: ...


@dataclass
class MemoryExportMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportMetric]
    order: list[str]

    def find(self, code: str) -> ExportMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportMetric) -> None:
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

    def list(self) -> list[ExportMetric]:
        out: list[ExportMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_metric_store() -> ExportMetricStore:
    return MemoryExportMetricStore(items={}, order=[])


@dataclass
class CachedExportMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportMetricStore
    entries: dict[str, ExportMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportMetric]:
        return self.inner.list()


def new_cached_export_metric_store(inner: MemoryExportMetricStore, ttl: int, clock: Clock) -> ExportMetricStore:
    return CachedExportMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportMetricQuery:
    """Selects export metrics. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportMetric]) -> list[ExportMetric]:
        matched: list[ExportMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_metrics(store: ExportMetricStore, query: ExportMetricQuery) -> list[ExportMetric]:
    return query.apply(store.list())


@dataclass
class ExportMetricReport:
    """Totals of export metrics by title."""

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


def build_export_metric_report(title: str, items: list[ExportMetric], clock: Clock) -> ExportMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ExportMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportMetricDesk:
    """Moves export metrics through their life cycle and keeps a journal of what it did."""

    store: ExportMetricStore
    validator: ExportMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportMetricStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportMetricStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_export_metric_desk(store: ExportMetricStore, clock: Clock) -> ExportMetricDesk:
    return ExportMetricDesk(store=store, validator=default_export_metric_validator(), clock=clock, journal=[])


def export_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38149.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38149.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_export_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_export_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def export_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_seasonal_snapshot_proposals_for_metric(items: list[SeasonalSnapshotProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_export_metrics_from_proposal(items: list[SeasonalSnapshotProposal]) -> list[ExportMetric]:
    out: list[ExportMetric] = []
    for item in items:
        derived = new_export_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_export_metric(item: ExportMetric) -> str:
    return normalize_snapshot_policy_code(item.code)
