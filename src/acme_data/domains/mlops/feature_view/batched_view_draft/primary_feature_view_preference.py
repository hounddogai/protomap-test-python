"""Primary feature view preferences: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_assignment import (
    PrimaryTrainingRunAssignment,
)
from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_manifest import (
    primary_training_run_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryFeatureViewPreferenceStatus(StrEnum):
    """Where a primary feature view preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryFeatureViewPreference:
    """One primary feature view preference, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    sequence: int
    column: str
    updated_at: int
    dataset_id: str
    status: PrimaryFeatureViewPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryFeatureViewPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryFeatureViewPreferenceStatus) -> bool:
        match self.status:
            case PrimaryFeatureViewPreferenceStatus.CREATED:
                return next_ == PrimaryFeatureViewPreferenceStatus.PUBLISHED or next_ == PrimaryFeatureViewPreferenceStatus.RETIRED
            case PrimaryFeatureViewPreferenceStatus.VALIDATED:
                match next_:
                    case PrimaryFeatureViewPreferenceStatus.PUBLISHED:
                        return True
                return False
            case PrimaryFeatureViewPreferenceStatus.PUBLISHED:
                match next_:
                    case PrimaryFeatureViewPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryFeatureViewPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary feature view preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) - float(self.sequence), 2)

    def copy(self) -> PrimaryFeatureViewPreference:
        return PrimaryFeatureViewPreference(
            code=self.code,
            name=self.name,
            summary=self.summary,
            sequence=self.sequence,
            column=self.column,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_feature_view_preference(code: str, name: str) -> PrimaryFeatureViewPreference:
    """Starts a primary feature view preference in status created."""
    return PrimaryFeatureViewPreference(
        code=code,
        name=name,
        summary="",
        sequence=0,
        column="",
        updated_at=0,
        dataset_id="",
        status=PrimaryFeatureViewPreferenceStatus.CREATED,
    )


class PrimaryFeatureViewPreferenceRule(Protocol):
    """A rule a primary feature view preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryFeatureViewPreference) -> list[str]: ...


@dataclass
class PrimaryFeatureViewPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryFeatureViewPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryFeatureViewPreferenceRequiredColumnRule:
    message: str

    def check(self, item: PrimaryFeatureViewPreference) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryFeatureViewPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryFeatureViewPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryFeatureViewPreferenceAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: PrimaryFeatureViewPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is missing"]
        return []


@dataclass
class PrimaryFeatureViewPreferenceValidator:
    """Runs every rule of a primary feature view preference."""

    rules: list[PrimaryFeatureViewPreferenceRule]

    def validate(self, item: PrimaryFeatureViewPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryFeatureViewPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryFeatureViewPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_feature_view_preference_validator() -> PrimaryFeatureViewPreferenceValidator:
    return PrimaryFeatureViewPreferenceValidator(
        rules=[PrimaryFeatureViewPreferenceCodePrefixRule(prefix="Q"), PrimaryFeatureViewPreferenceRequiredColumnRule(message="primary feature view preference needs an entry"), PrimaryFeatureViewPreferenceCodeLengthRule(max_length=120), PrimaryFeatureViewPreferenceAllowedSummaryRule(allowed=[])],
    )


class PrimaryFeatureViewPreferenceStore(Protocol):
    """Keeps primary feature view preferences by code."""

    def find(self, code: str) -> PrimaryFeatureViewPreference | None: ...

    def save(self, item: PrimaryFeatureViewPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryFeatureViewPreference]: ...


@dataclass
class MemoryPrimaryFeatureViewPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryFeatureViewPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryFeatureViewPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryFeatureViewPreference) -> None:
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

    def list(self) -> list[PrimaryFeatureViewPreference]:
        out: list[PrimaryFeatureViewPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_feature_view_preference_store() -> PrimaryFeatureViewPreferenceStore:
    return MemoryPrimaryFeatureViewPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryFeatureViewPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryFeatureViewPreferenceStore
    entries: dict[str, PrimaryFeatureViewPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryFeatureViewPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryFeatureViewPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryFeatureViewPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryFeatureViewPreference]:
        return self.inner.list()


def new_cached_primary_feature_view_preference_store(
    inner: MemoryPrimaryFeatureViewPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryFeatureViewPreferenceStore:
    return CachedPrimaryFeatureViewPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryFeatureViewPreferenceQuery:
    """Selects primary feature view preferences. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryFeatureViewPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryFeatureViewPreference]) -> list[PrimaryFeatureViewPreference]:
        matched: list[PrimaryFeatureViewPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_feature_view_preferences(
    store: PrimaryFeatureViewPreferenceStore,
    query: PrimaryFeatureViewPreferenceQuery,
) -> list[PrimaryFeatureViewPreference]:
    return query.apply(store.list())


@dataclass
class PrimaryFeatureViewPreferenceReport:
    """Totals of primary feature view preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_primary_feature_view_preference_report(
    title: str,
    items: list[PrimaryFeatureViewPreference],
    clock: Clock,
) -> PrimaryFeatureViewPreferenceReport:
    groups: dict[str, list[PrimaryFeatureViewPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryFeatureViewPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return PrimaryFeatureViewPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryFeatureViewPreferenceCoordinator:
    """Moves primary feature view preferences through their life cycle and keeps a journal of what it did."""

    store: PrimaryFeatureViewPreferenceStore
    validator: PrimaryFeatureViewPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary feature view preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryFeatureViewPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary feature view preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryFeatureViewPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_primary_feature_view_preference_coordinator(
    store: PrimaryFeatureViewPreferenceStore,
    clock: Clock,
) -> PrimaryFeatureViewPreferenceCoordinator:
    return PrimaryFeatureViewPreferenceCoordinator(
        store=store,
        validator=default_primary_feature_view_preference_validator(),
        clock=clock,
        journal=[],
    )


def primary_feature_view_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_feature_view_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_primary_training_run_assignments_for_preference(
    items: list[PrimaryTrainingRunAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_primary_feature_view_preferences_from_assignment(
    items: list[PrimaryTrainingRunAssignment],
) -> list[PrimaryFeatureViewPreference]:
    out: list[PrimaryFeatureViewPreference] = []
    for item in items:
        derived = new_primary_feature_view_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_primary_feature_view_preference(item: PrimaryFeatureViewPreference) -> float:
    return primary_training_run_manifest_weight(1, True)
