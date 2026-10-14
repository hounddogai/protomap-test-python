"""Weighted exposure variances: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.snapshot.global_exposure_baseline import (
    global_exposure_baseline_bucket,
)
from acme_data.domains.experimentation.exposure.snapshot.scheduled_exposure_snapshot import (
    ScheduledExposureSnapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExposureVarianceStatus(StrEnum):
    """Where a weighted exposure variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedExposureVariance:
    """A weighted exposure variance as the exposure team keeps it."""

    code: str
    label: str
    created_at: int
    checksum: str
    source: str
    column: str
    dataset_id: str
    status: WeightedExposureVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExposureVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedExposureVarianceStatus) -> bool:
        match self.status:
            case WeightedExposureVarianceStatus.PLANNED:
                match next_:
                    case WeightedExposureVarianceStatus.COMPLETED:
                        return True
                return False
            case WeightedExposureVarianceStatus.SCHEDULED:
                return next_ == WeightedExposureVarianceStatus.COMPLETED or next_ == WeightedExposureVarianceStatus.CANCELLED
            case WeightedExposureVarianceStatus.IN_PROGRESS:
                match next_:
                    case WeightedExposureVarianceStatus.COMPLETED | WeightedExposureVarianceStatus.CANCELLED:
                        return True
                return False
            case WeightedExposureVarianceStatus.COMPLETED:
                match next_:
                    case WeightedExposureVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExposureVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted exposure variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted exposure variance'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> WeightedExposureVariance:
        return WeightedExposureVariance(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            checksum=self.checksum,
            source=self.source,
            column=self.column,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_exposure_variance(code: str, label: str) -> WeightedExposureVariance:
    """Starts a weighted exposure variance in status planned."""
    return WeightedExposureVariance(
        code=code,
        label=label,
        created_at=0,
        checksum="",
        source="",
        column="",
        dataset_id="",
        status=WeightedExposureVarianceStatus.PLANNED,
    )


class WeightedExposureVarianceRule(Protocol):
    """A rule a weighted exposure variance must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExposureVariance) -> list[str]: ...


@dataclass
class WeightedExposureVarianceRequiredSourceRule:
    message: str

    def check(self, item: WeightedExposureVariance) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureVarianceCodeLengthRule:
    max_length: int

    def check(self, item: WeightedExposureVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureVarianceSourceLengthRule:
    max_length: int

    def check(self, item: WeightedExposureVariance) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureVarianceCodePrefixRule:
    prefix: str

    def check(self, item: WeightedExposureVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedExposureVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedExposureVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class WeightedExposureVarianceValidator:
    """Runs every rule of a weighted exposure variance."""

    rules: list[WeightedExposureVarianceRule]

    def validate(self, item: WeightedExposureVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExposureVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExposureVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_exposure_variance_validator() -> WeightedExposureVarianceValidator:
    return WeightedExposureVarianceValidator(
        rules=[WeightedExposureVarianceRequiredSourceRule(message="weighted exposure variance needs a value"), WeightedExposureVarianceCodeLengthRule(max_length=1000), WeightedExposureVarianceSourceLengthRule(max_length=86400), WeightedExposureVarianceCodePrefixRule(prefix="OPS"), WeightedExposureVarianceAllowedCodeRule(allowed=[])],
    )


class WeightedExposureVarianceStore(Protocol):
    """Keeps weighted exposure variances by code."""

    def find(self, code: str) -> WeightedExposureVariance | None: ...

    def save(self, item: WeightedExposureVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExposureVariance]: ...


@dataclass
class MemoryWeightedExposureVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExposureVariance]
    order: list[str]

    def find(self, code: str) -> WeightedExposureVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExposureVariance) -> None:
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

    def list(self) -> list[WeightedExposureVariance]:
        out: list[WeightedExposureVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_exposure_variance_store() -> WeightedExposureVarianceStore:
    return MemoryWeightedExposureVarianceStore(items={}, order=[])


@dataclass
class CachedWeightedExposureVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExposureVarianceStore
    entries: dict[str, WeightedExposureVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExposureVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExposureVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExposureVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExposureVariance]:
        return self.inner.list()


def new_cached_weighted_exposure_variance_store(
    inner: MemoryWeightedExposureVarianceStore,
    ttl: int,
    clock: Clock,
) -> WeightedExposureVarianceStore:
    return CachedWeightedExposureVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExposureVarianceQuery:
    """Selects weighted exposure variances. Empty fields match all."""

    source: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExposureVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExposureVariance]) -> list[WeightedExposureVariance]:
        matched: list[WeightedExposureVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_exposure_variances(
    store: WeightedExposureVarianceStore,
    query: WeightedExposureVarianceQuery,
) -> list[WeightedExposureVariance]:
    return query.apply(store.list())


@dataclass
class WeightedExposureVarianceReport:
    """Totals of weighted exposure variances by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_exposure_variance_report(
    title: str,
    items: list[WeightedExposureVariance],
    clock: Clock,
) -> WeightedExposureVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExposureVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExposureVarianceService:
    """Moves weighted exposure variances through their life cycle and keeps a journal of what it did."""

    store: WeightedExposureVarianceStore
    validator: WeightedExposureVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExposureVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExposureVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_weighted_exposure_variance_service(
    store: WeightedExposureVarianceStore,
    clock: Clock,
) -> WeightedExposureVarianceService:
    return WeightedExposureVarianceService(
        store=store,
        validator=default_weighted_exposure_variance_validator(),
        clock=clock,
        journal=[],
    )


def normalize_weighted_exposure_variance_code(code: str) -> str:
    """Puts a weighted exposure variance code in its canonical WEV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEV-"):
        return clean
    return f"WEV-{clean.replace(' ', '-')}"


def weighted_exposure_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def weighted_exposure_variance_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_scheduled_exposure_snapshots_for_variance(items: list[ScheduledExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_exposure_variances_from_snapshot(
    items: list[ScheduledExposureSnapshot],
) -> list[WeightedExposureVariance]:
    out: list[WeightedExposureVariance] = []
    for item in items:
        derived = new_weighted_exposure_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_weighted_exposure_variance(item: WeightedExposureVariance) -> str:
    return global_exposure_baseline_bucket(item.measured_value())
