"""Lenient metric ledgers: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_claim.fallback_experiment_claim import (
    FallbackExperimentClaim,
    fallback_experiment_claim_bucket,
)
from acme_data.domains.experimentation.metric.metric_exception.regional_metric_summary import (
    RegionalMetricSummary,
    normalize_regional_metric_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LenientMetricLedgerStatus(StrEnum):
    """Where a lenient metric ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientMetricLedger:
    """A lenient metric ledger as the metric team keeps it."""

    code: str
    title: str
    accuracy: float
    revision: int
    expires_at: int
    window_days: int
    label: str
    status: LenientMetricLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMetricLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientMetricLedgerStatus) -> bool:
        match self.status:
            case LenientMetricLedgerStatus.PLANNED:
                match next_:
                    case LenientMetricLedgerStatus.IN_PROGRESS | LenientMetricLedgerStatus.CANCELLED:
                        return True
                return False
            case LenientMetricLedgerStatus.SCHEDULED:
                return next_ == LenientMetricLedgerStatus.IN_PROGRESS or next_ == LenientMetricLedgerStatus.CANCELLED
            case LenientMetricLedgerStatus.IN_PROGRESS:
                return next_ == LenientMetricLedgerStatus.COMPLETED or next_ == LenientMetricLedgerStatus.CANCELLED
            case LenientMetricLedgerStatus.COMPLETED:
                match next_:
                    case LenientMetricLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMetricLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient metric ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.accuracy * float(self.window_days), 2)

    def copy(self) -> LenientMetricLedger:
        return LenientMetricLedger(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            revision=self.revision,
            expires_at=self.expires_at,
            window_days=self.window_days,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_metric_ledger(code: str, title: str) -> LenientMetricLedger:
    """Starts a lenient metric ledger in status planned."""
    return LenientMetricLedger(
        code=code,
        title=title,
        accuracy=0.0,
        revision=0,
        expires_at=0,
        window_days=0,
        label="",
        status=LenientMetricLedgerStatus.PLANNED,
    )


class LenientMetricLedgerRule(Protocol):
    """A rule a lenient metric ledger must pass. Check returns its problems, or none."""

    def check(self, item: LenientMetricLedger) -> list[str]: ...


@dataclass
class LenientMetricLedgerRequiredLabelRule:
    message: str

    def check(self, item: LenientMetricLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricLedgerWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientMetricLedger) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientMetricLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LenientMetricLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMetricLedgerCodeLengthRule:
    max_length: int

    def check(self, item: LenientMetricLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMetricLedgerValidator:
    """Runs every rule of a lenient metric ledger."""

    rules: list[LenientMetricLedgerRule]

    def validate(self, item: LenientMetricLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMetricLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMetricLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_metric_ledger_validator() -> LenientMetricLedgerValidator:
    return LenientMetricLedgerValidator(
        rules=[LenientMetricLedgerRequiredLabelRule(message="lenient metric ledger needs this field"), LenientMetricLedgerWindowDaysRangeRule(min=80, max=1000), LenientMetricLedgerCodePrefixRule(prefix="REF"), LenientMetricLedgerCodeLengthRule(max_length=1000)],
    )


class LenientMetricLedgerStore(Protocol):
    """Keeps lenient metric ledgers by code."""

    def find(self, code: str) -> LenientMetricLedger | None: ...

    def save(self, item: LenientMetricLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMetricLedger]: ...


@dataclass
class MemoryLenientMetricLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMetricLedger]
    order: list[str]

    def find(self, code: str) -> LenientMetricLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMetricLedger) -> None:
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

    def list(self) -> list[LenientMetricLedger]:
        out: list[LenientMetricLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_metric_ledger_store() -> LenientMetricLedgerStore:
    return MemoryLenientMetricLedgerStore(items={}, order=[])


@dataclass
class CachedLenientMetricLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMetricLedgerStore
    entries: dict[str, LenientMetricLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMetricLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMetricLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMetricLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMetricLedger]:
        return self.inner.list()


def new_cached_lenient_metric_ledger_store(
    inner: MemoryLenientMetricLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientMetricLedgerStore:
    return CachedLenientMetricLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMetricLedgerQuery:
    """Selects lenient metric ledgers. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMetricLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMetricLedger]) -> list[LenientMetricLedger]:
        matched: list[LenientMetricLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_metric_ledgers(
    store: LenientMetricLedgerStore,
    query: LenientMetricLedgerQuery,
) -> list[LenientMetricLedger]:
    return query.apply(store.list())


@dataclass
class LenientMetricLedgerCoordinator:
    """Moves lenient metric ledgers through their life cycle and keeps a journal of what it did."""

    store: LenientMetricLedgerStore
    validator: LenientMetricLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient metric ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMetricLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient metric ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMetricLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_metric_ledger_coordinator(
    store: LenientMetricLedgerStore,
    clock: Clock,
) -> LenientMetricLedgerCoordinator:
    return LenientMetricLedgerCoordinator(
        store=store,
        validator=default_lenient_metric_ledger_validator(),
        clock=clock,
        journal=[],
    )


def classify_lenient_metric_ledger(score: float) -> str:
    """Names the band a lenient metric ledger score falls in."""
    if score < 11.5:
        return "minimal"
    if score < 36.9:
        return "low"
    if score < 44.1:
        return "critical"
    if score < 79.9:
        return "medium"
    return "watch"


def lenient_metric_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_fallback_experiment_claims_for_ledger(items: list[FallbackExperimentClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_lenient_metric_ledgers_from_claim(items: list[FallbackExperimentClaim]) -> list[LenientMetricLedger]:
    out: list[LenientMetricLedger] = []
    for item in items:
        derived = new_lenient_metric_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_lenient_metric_ledger(item: LenientMetricLedger) -> str:
    return fallback_experiment_claim_bucket(item.effective_value())


def summarize_regional_metric_summaries_for_ledger(items: list[RegionalMetricSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_lenient_metric_ledgers_from_summary(items: list[RegionalMetricSummary]) -> list[LenientMetricLedger]:
    out: list[LenientMetricLedger] = []
    for item in items:
        derived = new_lenient_metric_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_lenient_metric_ledger(item: LenientMetricLedger) -> str:
    return normalize_regional_metric_summary_code(item.code)
