"""Experiment overrides: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class ExperimentOverrideStatus(StrEnum):
    """Where a experiment override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExperimentOverride:
    """The record of a experiment override and its current status."""

    code: str
    label: str
    title: str
    grace_days: int
    dataset_id: str
    bytes_scanned: int
    revision: int
    reviewer: str
    status: ExperimentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExperimentOverrideStatus) -> bool:
        match self.status:
            case ExperimentOverrideStatus.PROPOSED:
                return next_ == ExperimentOverrideStatus.APPROVED
            case ExperimentOverrideStatus.APPROVED:
                return next_ == ExperimentOverrideStatus.REJECTED or next_ == ExperimentOverrideStatus.WITHDRAWN
            case ExperimentOverrideStatus.REJECTED:
                match next_:
                    case ExperimentOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.grace_days) + float(self.bytes_scanned), 2)

    def copy(self) -> ExperimentOverride:
        return ExperimentOverride(
            code=self.code,
            label=self.label,
            title=self.title,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_override(code: str, label: str) -> ExperimentOverride:
    """Starts a experiment override in status proposed."""
    return ExperimentOverride(
        code=code,
        label=label,
        title="",
        grace_days=0,
        dataset_id="",
        bytes_scanned=0,
        revision=0,
        reviewer="",
        status=ExperimentOverrideStatus.PROPOSED,
    )


class ExperimentOverrideRule(Protocol):
    """A rule a experiment override must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentOverride) -> list[str]: ...


@dataclass
class ExperimentOverrideDatasetIdLengthRule:
    max_length: int

    def check(self, item: ExperimentOverride) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentOverrideRequiredLabelRule:
    message: str

    def check(self, item: ExperimentOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentOverrideValidator:
    """Runs every rule of a experiment override."""

    rules: list[ExperimentOverrideRule]

    def validate(self, item: ExperimentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_override_validator() -> ExperimentOverrideValidator:
    return ExperimentOverrideValidator(
        rules=[ExperimentOverrideDatasetIdLengthRule(max_length=1000), ExperimentOverrideCodeLengthRule(max_length=64), ExperimentOverrideRequiredLabelRule(message="experiment override needs a value")],
    )


class ExperimentOverrideStore(Protocol):
    """Keeps experiment overrides by code."""

    def find(self, code: str) -> ExperimentOverride | None: ...

    def save(self, item: ExperimentOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentOverride]: ...


@dataclass
class MemoryExperimentOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentOverride]
    order: list[str]

    def find(self, code: str) -> ExperimentOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentOverride) -> None:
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

    def list(self) -> list[ExperimentOverride]:
        out: list[ExperimentOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_override_store() -> ExperimentOverrideStore:
    return MemoryExperimentOverrideStore(items={}, order=[])


@dataclass
class CachedExperimentOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentOverrideStore
    entries: dict[str, ExperimentOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentOverride]:
        return self.inner.list()


def new_cached_experiment_override_store(
    inner: MemoryExperimentOverrideStore,
    ttl: int,
    clock: Clock,
) -> ExperimentOverrideStore:
    return CachedExperimentOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentOverrideQuery:
    """Selects experiment overrides. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentOverride]) -> list[ExperimentOverride]:
        matched: list[ExperimentOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_overrides(
    store: ExperimentOverrideStore,
    query: ExperimentOverrideQuery,
) -> list[ExperimentOverride]:
    return query.apply(store.list())


@dataclass
class ExperimentOverrideCoordinator:
    """Moves experiment overrides through their life cycle and keeps a journal of what it did."""

    store: ExperimentOverrideStore
    validator: ExperimentOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_experiment_override_coordinator(
    store: ExperimentOverrideStore,
    clock: Clock,
) -> ExperimentOverrideCoordinator:
    return ExperimentOverrideCoordinator(
        store=store,
        validator=default_experiment_override_validator(),
        clock=clock,
        journal=[],
    )


def merge_experiment_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def experiment_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_experiment_override_code(code: str) -> str:
    """Puts a experiment override code in its canonical EO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EO-"):
        return clean
    return f"EO-{clean.replace(' ', '-')}"
