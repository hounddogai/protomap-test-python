"""Experiment mappings: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.record_item.variant_checkpoint import (
    VariantCheckpoint,
    normalize_variant_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ExperimentMappingStatus(StrEnum):
    """Where a experiment mapping is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentMapping:
    """One experiment mapping, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    feature_name: str
    contact_email: str
    duration_minutes: int
    discount: float
    accuracy: float
    country: str
    status: ExperimentMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentMappingStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentMappingStatus) -> bool:
        match self.status:
            case ExperimentMappingStatus.PLANNED:
                return next_ == ExperimentMappingStatus.SCHEDULED or next_ == ExperimentMappingStatus.COMPLETED
            case ExperimentMappingStatus.SCHEDULED:
                match next_:
                    case ExperimentMappingStatus.COMPLETED | ExperimentMappingStatus.CANCELLED:
                        return True
                return False
            case ExperimentMappingStatus.IN_PROGRESS:
                return next_ == ExperimentMappingStatus.COMPLETED or next_ == ExperimentMappingStatus.CANCELLED
            case ExperimentMappingStatus.COMPLETED:
                match next_:
                    case ExperimentMappingStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.discount + self.accuracy, 2)

    def copy(self) -> ExperimentMapping:
        return ExperimentMapping(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            discount=self.discount,
            accuracy=self.accuracy,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_experiment_mapping(code: str, label: str) -> ExperimentMapping:
    """Starts a experiment mapping in status planned."""
    return ExperimentMapping(
        code=code,
        label=label,
        external_ref="",
        feature_name="",
        contact_email="",
        duration_minutes=0,
        discount=0.0,
        accuracy=0.0,
        country="",
        status=ExperimentMappingStatus.PLANNED,
    )


class ExperimentMappingRule(Protocol):
    """A rule a experiment mapping must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentMapping) -> list[str]: ...


@dataclass
class ExperimentMappingRequiredExternalRefRule:
    message: str

    def check(self, item: ExperimentMapping) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentMappingLabelLengthRule:
    max_length: int

    def check(self, item: ExperimentMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentMappingRequiredFeatureNameRule:
    message: str

    def check(self, item: ExperimentMapping) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: ExperimentMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentMappingCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentMappingValidator:
    """Runs every rule of a experiment mapping."""

    rules: list[ExperimentMappingRule]

    def validate(self, item: ExperimentMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_mapping_validator() -> ExperimentMappingValidator:
    return ExperimentMappingValidator(
        rules=[ExperimentMappingRequiredExternalRefRule(message="experiment mapping needs this field"), ExperimentMappingLabelLengthRule(max_length=255), ExperimentMappingRequiredFeatureNameRule(message="experiment mapping needs a value"), ExperimentMappingFeatureNameLengthRule(max_length=86400), ExperimentMappingCodePrefixRule(prefix="OPS")],
    )


class ExperimentMappingStore(Protocol):
    """Keeps experiment mappings by code."""

    def find(self, code: str) -> ExperimentMapping | None: ...

    def save(self, item: ExperimentMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentMapping]: ...


@dataclass
class MemoryExperimentMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentMapping]
    order: list[str]

    def find(self, code: str) -> ExperimentMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentMapping) -> None:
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

    def list(self) -> list[ExperimentMapping]:
        out: list[ExperimentMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_mapping_store() -> ExperimentMappingStore:
    return MemoryExperimentMappingStore(items={}, order=[])


@dataclass
class CachedExperimentMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentMappingStore
    entries: dict[str, ExperimentMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentMapping]:
        return self.inner.list()


def new_cached_experiment_mapping_store(
    inner: MemoryExperimentMappingStore,
    ttl: int,
    clock: Clock,
) -> ExperimentMappingStore:
    return CachedExperimentMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentMappingQuery:
    """Selects experiment mappings. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentMapping]) -> list[ExperimentMapping]:
        matched: list[ExperimentMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_mappings(
    store: ExperimentMappingStore,
    query: ExperimentMappingQuery,
) -> list[ExperimentMapping]:
    return query.apply(store.list())


@dataclass
class ExperimentMappingWorkflow:
    """Moves experiment mappings through their life cycle and keeps a journal of what it did."""

    store: ExperimentMappingStore
    validator: ExperimentMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentMappingStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentMappingStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_experiment_mapping_workflow(store: ExperimentMappingStore, clock: Clock) -> ExperimentMappingWorkflow:
    return ExperimentMappingWorkflow(
        store=store,
        validator=default_experiment_mapping_validator(),
        clock=clock,
        journal=[],
    )


def experiment_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def experiment_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_variant_checkpoints_for_mapping(items: list[VariantCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_experiment_mappings_from_checkpoint(items: list[VariantCheckpoint]) -> list[ExperimentMapping]:
    out: list[ExperimentMapping] = []
    for item in items:
        derived = new_experiment_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_experiment_mapping(item: ExperimentMapping) -> str:
    return normalize_variant_checkpoint_code(item.code)
