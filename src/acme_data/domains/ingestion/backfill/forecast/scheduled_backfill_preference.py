"""Scheduled backfill preferences: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.quota.sync_run_quota import SyncRunQuota, sync_run_quota_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ScheduledBackfillPreferenceStatus(StrEnum):
    """Where a scheduled backfill preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledBackfillPreference:
    """A scheduled backfill preference. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    created_at: int
    partition: str
    threshold: float
    segment: str
    sequence: int
    status: ScheduledBackfillPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBackfillPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledBackfillPreferenceStatus) -> bool:
        match self.status:
            case ScheduledBackfillPreferenceStatus.PROPOSED:
                return next_ == ScheduledBackfillPreferenceStatus.WITHDRAWN
            case ScheduledBackfillPreferenceStatus.APPROVED:
                match next_:
                    case ScheduledBackfillPreferenceStatus.REJECTED | ScheduledBackfillPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledBackfillPreferenceStatus.REJECTED:
                return next_ == ScheduledBackfillPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledBackfillPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled backfill preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled backfill preference'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.created_at) - float(self.sequence), 2)

    def copy(self) -> ScheduledBackfillPreference:
        return ScheduledBackfillPreference(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            created_at=self.created_at,
            partition=self.partition,
            threshold=self.threshold,
            segment=self.segment,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_backfill_preference(code: str, label: str) -> ScheduledBackfillPreference:
    """Starts a scheduled backfill preference in status proposed."""
    return ScheduledBackfillPreference(
        code=code,
        label=label,
        feature_name="",
        created_at=0,
        partition="",
        threshold=0.0,
        segment="",
        sequence=0,
        status=ScheduledBackfillPreferenceStatus.PROPOSED,
    )


class ScheduledBackfillPreferenceRule(Protocol):
    """A rule a scheduled backfill preference must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBackfillPreference) -> list[str]: ...


@dataclass
class ScheduledBackfillPreferenceRequiredLabelRule:
    message: str

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBackfillPreferenceSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledBackfillPreferenceThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBackfillPreferenceRequiredFeatureNameRule:
    message: str

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBackfillPreferenceCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBackfillPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledBackfillPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBackfillPreferenceValidator:
    """Runs every rule of a scheduled backfill preference."""

    rules: list[ScheduledBackfillPreferenceRule]

    def validate(self, item: ScheduledBackfillPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledBackfillPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBackfillPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_backfill_preference_validator() -> ScheduledBackfillPreferenceValidator:
    return ScheduledBackfillPreferenceValidator(
        rules=[ScheduledBackfillPreferenceRequiredLabelRule(message="scheduled backfill preference needs a value"), ScheduledBackfillPreferenceSequenceRangeRule(min=16, max=3600), ScheduledBackfillPreferenceThresholdRangeRule(min=9.8, max=3794.9), ScheduledBackfillPreferenceRequiredFeatureNameRule(message="scheduled backfill preference needs a value"), ScheduledBackfillPreferenceCreatedAtRangeRule(min=1000, max=1000), ScheduledBackfillPreferenceLabelLengthRule(max_length=64)],
    )


class ScheduledBackfillPreferenceStore(Protocol):
    """Keeps scheduled backfill preferences by code."""

    def find(self, code: str) -> ScheduledBackfillPreference | None: ...

    def save(self, item: ScheduledBackfillPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBackfillPreference]: ...


@dataclass
class MemoryScheduledBackfillPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBackfillPreference]
    order: list[str]

    def find(self, code: str) -> ScheduledBackfillPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBackfillPreference) -> None:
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

    def list(self) -> list[ScheduledBackfillPreference]:
        out: list[ScheduledBackfillPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_backfill_preference_store() -> ScheduledBackfillPreferenceStore:
    return MemoryScheduledBackfillPreferenceStore(items={}, order=[])


@dataclass
class CachedScheduledBackfillPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBackfillPreferenceStore
    entries: dict[str, ScheduledBackfillPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBackfillPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBackfillPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBackfillPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBackfillPreference]:
        return self.inner.list()


def new_cached_scheduled_backfill_preference_store(
    inner: MemoryScheduledBackfillPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBackfillPreferenceStore:
    return CachedScheduledBackfillPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBackfillPreferenceQuery:
    """Selects scheduled backfill preferences. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBackfillPreference) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBackfillPreference]) -> list[ScheduledBackfillPreference]:
        matched: list[ScheduledBackfillPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_backfill_preferences(
    store: ScheduledBackfillPreferenceStore,
    query: ScheduledBackfillPreferenceQuery,
) -> list[ScheduledBackfillPreference]:
    return query.apply(store.list())


@dataclass
class ScheduledBackfillPreferenceWorkflow:
    """Moves scheduled backfill preferences through their life cycle and keeps a journal of what it did."""

    store: ScheduledBackfillPreferenceStore
    validator: ScheduledBackfillPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled backfill preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledBackfillPreferenceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled backfill preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledBackfillPreferenceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_scheduled_backfill_preference_workflow(
    store: ScheduledBackfillPreferenceStore,
    clock: Clock,
) -> ScheduledBackfillPreferenceWorkflow:
    return ScheduledBackfillPreferenceWorkflow(
        store=store,
        validator=default_scheduled_backfill_preference_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_backfill_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def scheduled_backfill_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19110.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19110.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_backfill_preference_code(code: str) -> str:
    """Puts a scheduled backfill preference code in its canonical SBP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBP-"):
        return clean
    return f"SBP-{clean.replace(' ', '-')}"


def summarize_sync_run_quotas_for_preference(items: list[SyncRunQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_backfill_preferences_from_quota(
    items: list[SyncRunQuota],
) -> list[ScheduledBackfillPreference]:
    out: list[ScheduledBackfillPreference] = []
    for item in items:
        derived = new_scheduled_backfill_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_scheduled_backfill_preference(item: ScheduledBackfillPreference) -> str:
    return sync_run_quota_bucket(item.projected_exposure())
