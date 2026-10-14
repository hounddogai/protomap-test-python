"""Primary variant checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.segment.seasonal_exposure_forecast import (
    SeasonalExposureForecast,
    classify_seasonal_exposure_forecast,
)
from acme_data.domains.experimentation.metric.plan.scheduled_metric_entry import (
    ScheduledMetricEntry,
    classify_scheduled_metric_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryVariantCheckpointStatus(StrEnum):
    """Where a primary variant checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryVariantCheckpoint:
    """A primary variant checkpoint as the variant team keeps it."""

    code: str
    title: str
    updated_at: int
    row_count: int
    summary: str
    minimum: float
    category: str
    status: PrimaryVariantCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryVariantCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryVariantCheckpointStatus) -> bool:
        match self.status:
            case PrimaryVariantCheckpointStatus.IDLE:
                match next_:
                    case PrimaryVariantCheckpointStatus.DRAINING:
                        return True
                return False
            case PrimaryVariantCheckpointStatus.WARMING:
                return next_ == PrimaryVariantCheckpointStatus.READY or next_ == PrimaryVariantCheckpointStatus.DRAINING
            case PrimaryVariantCheckpointStatus.READY:
                match next_:
                    case PrimaryVariantCheckpointStatus.DRAINING | PrimaryVariantCheckpointStatus.STOPPED:
                        return True
                return False
            case PrimaryVariantCheckpointStatus.DRAINING:
                return next_ == PrimaryVariantCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryVariantCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary variant checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'primary variant checkpoint'} {self.code}"

    def effective_load(self) -> float:
        return round(self.minimum - float(self.updated_at), 2)

    def copy(self) -> PrimaryVariantCheckpoint:
        return PrimaryVariantCheckpoint(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            row_count=self.row_count,
            summary=self.summary,
            minimum=self.minimum,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_variant_checkpoint(code: str, title: str) -> PrimaryVariantCheckpoint:
    """Starts a primary variant checkpoint in status idle."""
    return PrimaryVariantCheckpoint(
        code=code,
        title=title,
        updated_at=0,
        row_count=0,
        summary="",
        minimum=0.0,
        category="",
        status=PrimaryVariantCheckpointStatus.IDLE,
    )


class PrimaryVariantCheckpointRule(Protocol):
    """A rule a primary variant checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryVariantCheckpoint) -> list[str]: ...


@dataclass
class PrimaryVariantCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryVariantCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryVariantCheckpointAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PrimaryVariantCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class PrimaryVariantCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryVariantCheckpoint) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PrimaryVariantCheckpointRequiredTitleRule:
    message: str

    def check(self, item: PrimaryVariantCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryVariantCheckpointValidator:
    """Runs every rule of a primary variant checkpoint."""

    rules: list[PrimaryVariantCheckpointRule]

    def validate(self, item: PrimaryVariantCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryVariantCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryVariantCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_variant_checkpoint_validator() -> PrimaryVariantCheckpointValidator:
    return PrimaryVariantCheckpointValidator(
        rules=[PrimaryVariantCheckpointCodePrefixRule(prefix="Q"), PrimaryVariantCheckpointAllowedTitleRule(allowed=[]), PrimaryVariantCheckpointRowCountRangeRule(min=32, max=32), PrimaryVariantCheckpointRequiredTitleRule(message="primary variant checkpoint needs this field")],
    )


class PrimaryVariantCheckpointStore(Protocol):
    """Keeps primary variant checkpoints by code."""

    def find(self, code: str) -> PrimaryVariantCheckpoint | None: ...

    def save(self, item: PrimaryVariantCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryVariantCheckpoint]: ...


@dataclass
class MemoryPrimaryVariantCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryVariantCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryVariantCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryVariantCheckpoint) -> None:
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

    def list(self) -> list[PrimaryVariantCheckpoint]:
        out: list[PrimaryVariantCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_variant_checkpoint_store() -> PrimaryVariantCheckpointStore:
    return MemoryPrimaryVariantCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryVariantCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryVariantCheckpointStore
    entries: dict[str, PrimaryVariantCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryVariantCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryVariantCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryVariantCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryVariantCheckpoint]:
        return self.inner.list()


def new_cached_primary_variant_checkpoint_store(
    inner: MemoryPrimaryVariantCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryVariantCheckpointStore:
    return CachedPrimaryVariantCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryVariantCheckpointQuery:
    """Selects primary variant checkpoints. Empty fields match all."""

    category: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryVariantCheckpoint) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryVariantCheckpoint]) -> list[PrimaryVariantCheckpoint]:
        matched: list[PrimaryVariantCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_variant_checkpoints(
    store: PrimaryVariantCheckpointStore,
    query: PrimaryVariantCheckpointQuery,
) -> list[PrimaryVariantCheckpoint]:
    return query.apply(store.list())


@dataclass
class PrimaryVariantCheckpointReport:
    """Totals of primary variant checkpoints by category."""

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


def build_primary_variant_checkpoint_report(
    title: str,
    items: list[PrimaryVariantCheckpoint],
    clock: Clock,
) -> PrimaryVariantCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryVariantCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryVariantCheckpointDesk:
    """Moves primary variant checkpoints through their life cycle and keeps a journal of what it did."""

    store: PrimaryVariantCheckpointStore
    validator: PrimaryVariantCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryVariantCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary variant checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryVariantCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_variant_checkpoint_desk(
    store: PrimaryVariantCheckpointStore,
    clock: Clock,
) -> PrimaryVariantCheckpointDesk:
    return PrimaryVariantCheckpointDesk(
        store=store,
        validator=default_primary_variant_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def primary_variant_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_variant_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_seasonal_exposure_forecasts_for_checkpoint(items: list[SeasonalExposureForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_variant_checkpoints_from_forecast(
    items: list[SeasonalExposureForecast],
) -> list[PrimaryVariantCheckpoint]:
    out: list[PrimaryVariantCheckpoint] = []
    for item in items:
        derived = new_primary_variant_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_primary_variant_checkpoint(item: PrimaryVariantCheckpoint) -> str:
    return classify_seasonal_exposure_forecast(item.effective_load())


def summarize_scheduled_metric_entries_for_checkpoint(items: list[ScheduledMetricEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_primary_variant_checkpoints_from_entry(
    items: list[ScheduledMetricEntry],
) -> list[PrimaryVariantCheckpoint]:
    out: list[PrimaryVariantCheckpoint] = []
    for item in items:
        derived = new_primary_variant_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_primary_variant_checkpoint_extra(item: PrimaryVariantCheckpoint) -> str:
    return classify_scheduled_metric_entry(item.effective_load())
