"""Default cell run summaries: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.proposal.cell_run_proposal import CellRunProposal
from acme_data.domains.notebooks.cell_run.proposal.default_cell_run_estimate import (
    normalize_default_cell_run_estimate_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultCellRunSummaryStatus(StrEnum):
    """Where a default cell run summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultCellRunSummary:
    """One default cell run summary, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    unit: str
    quantity: int
    freshness_hours: int
    ceiling: float
    timezone: str
    starts_at: int
    status: DefaultCellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCellRunSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultCellRunSummaryStatus) -> bool:
        match self.status:
            case DefaultCellRunSummaryStatus.CREATED:
                return next_ == DefaultCellRunSummaryStatus.PUBLISHED or next_ == DefaultCellRunSummaryStatus.RETIRED
            case DefaultCellRunSummaryStatus.VALIDATED:
                match next_:
                    case DefaultCellRunSummaryStatus.PUBLISHED | DefaultCellRunSummaryStatus.RETIRED:
                        return True
                return False
            case DefaultCellRunSummaryStatus.PUBLISHED:
                return next_ == DefaultCellRunSummaryStatus.RETIRED
        return False

    def move_to(self, next_: DefaultCellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default cell run summary'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.quantity) - float(self.window_days), 2)

    def copy(self) -> DefaultCellRunSummary:
        return DefaultCellRunSummary(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            unit=self.unit,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            timezone=self.timezone,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_default_cell_run_summary(code: str, label: str) -> DefaultCellRunSummary:
    """Starts a default cell run summary in status created."""
    return DefaultCellRunSummary(
        code=code,
        label=label,
        window_days=0,
        unit="",
        quantity=0,
        freshness_hours=0,
        ceiling=0.0,
        timezone="",
        starts_at=0,
        status=DefaultCellRunSummaryStatus.CREATED,
    )


class DefaultCellRunSummaryRule(Protocol):
    """A rule a default cell run summary must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCellRunSummary) -> list[str]: ...


@dataclass
class DefaultCellRunSummaryRequiredCodeRule:
    message: str

    def check(self, item: DefaultCellRunSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunSummaryRequiredLabelRule:
    message: str

    def check(self, item: DefaultCellRunSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunSummaryRequiredUnitRule:
    message: str

    def check(self, item: DefaultCellRunSummary) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunSummaryCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCellRunSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCellRunSummaryValidator:
    """Runs every rule of a default cell run summary."""

    rules: list[DefaultCellRunSummaryRule]

    def validate(self, item: DefaultCellRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCellRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCellRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cell_run_summary_validator() -> DefaultCellRunSummaryValidator:
    return DefaultCellRunSummaryValidator(
        rules=[DefaultCellRunSummaryRequiredCodeRule(message="default cell run summary needs an entry"), DefaultCellRunSummaryRequiredLabelRule(message="default cell run summary needs this field"), DefaultCellRunSummaryRequiredUnitRule(message="default cell run summary needs an entry"), DefaultCellRunSummaryCodePrefixRule(prefix="OPS")],
    )


class DefaultCellRunSummaryStore(Protocol):
    """Keeps default cell run summaries by code."""

    def find(self, code: str) -> DefaultCellRunSummary | None: ...

    def save(self, item: DefaultCellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCellRunSummary]: ...


@dataclass
class MemoryDefaultCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCellRunSummary]
    order: list[str]

    def find(self, code: str) -> DefaultCellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCellRunSummary) -> None:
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

    def list(self) -> list[DefaultCellRunSummary]:
        out: list[DefaultCellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cell_run_summary_store() -> DefaultCellRunSummaryStore:
    return MemoryDefaultCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedDefaultCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCellRunSummaryStore
    entries: dict[str, DefaultCellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCellRunSummary]:
        return self.inner.list()


def new_cached_default_cell_run_summary_store(
    inner: MemoryDefaultCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> DefaultCellRunSummaryStore:
    return CachedDefaultCellRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCellRunSummaryQuery:
    """Selects default cell run summaries. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCellRunSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCellRunSummary]) -> list[DefaultCellRunSummary]:
        matched: list[DefaultCellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cell_run_summaries(
    store: DefaultCellRunSummaryStore,
    query: DefaultCellRunSummaryQuery,
) -> list[DefaultCellRunSummary]:
    return query.apply(store.list())


@dataclass
class DefaultCellRunSummaryManager:
    """Moves default cell run summaries through their life cycle and keeps a journal of what it did."""

    store: DefaultCellRunSummaryStore
    validator: DefaultCellRunSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCellRunSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCellRunSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_cell_run_summary_manager(
    store: DefaultCellRunSummaryStore,
    clock: Clock,
) -> DefaultCellRunSummaryManager:
    return DefaultCellRunSummaryManager(
        store=store,
        validator=default_default_cell_run_summary_validator(),
        clock=clock,
        journal=[],
    )


def classify_default_cell_run_summary(score: float) -> str:
    """Names the band a default cell run summary score falls in."""
    if score < 4.9:
        return "critical"
    if score < 46.2:
        return "low"
    if score < 87.6:
        return "medium"
    if score < 93.3:
        return "ok"
    return "high"


def probe_default_cell_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cell-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_cell_run_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_cell_run_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cell_run_proposals_for_summary(items: list[CellRunProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_default_cell_run_summaries_from_proposal(items: list[CellRunProposal]) -> list[DefaultCellRunSummary]:
    out: list[DefaultCellRunSummary] = []
    for item in items:
        derived = new_default_cell_run_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_default_cell_run_summary(item: DefaultCellRunSummary) -> str:
    return normalize_default_cell_run_estimate_code(item.code)
