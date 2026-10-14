"""Adaptive experiment agreements: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveExperimentAgreementStatus(StrEnum):
    """Where a adaptive experiment agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveExperimentAgreement:
    """A adaptive experiment agreement. Its code is unique within a tenant."""

    code: str
    label: str
    schema_version: int
    freshness_hours: int
    duration_minutes: int
    accuracy: float
    priority: int
    drift: float
    status: AdaptiveExperimentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentAgreementStatus) -> bool:
        match self.status:
            case AdaptiveExperimentAgreementStatus.OPEN:
                return next_ == AdaptiveExperimentAgreementStatus.IN_REVIEW
            case AdaptiveExperimentAgreementStatus.IN_REVIEW:
                match next_:
                    case AdaptiveExperimentAgreementStatus.RESOLVED | AdaptiveExperimentAgreementStatus.REOPENED:
                        return True
                return False
            case AdaptiveExperimentAgreementStatus.RESOLVED:
                match next_:
                    case AdaptiveExperimentAgreementStatus.REOPENED | AdaptiveExperimentAgreementStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveExperimentAgreementStatus.REOPENED:
                match next_:
                    case AdaptiveExperimentAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExperimentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(self.accuracy * float(self.priority), 2)

    def copy(self) -> AdaptiveExperimentAgreement:
        return AdaptiveExperimentAgreement(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            priority=self.priority,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_experiment_agreement(code: str, label: str) -> AdaptiveExperimentAgreement:
    """Starts a adaptive experiment agreement in status open."""
    return AdaptiveExperimentAgreement(
        code=code,
        label=label,
        schema_version=0,
        freshness_hours=0,
        duration_minutes=0,
        accuracy=0.0,
        priority=0,
        drift=0.0,
        status=AdaptiveExperimentAgreementStatus.OPEN,
    )


class AdaptiveExperimentAgreementRule(Protocol):
    """A rule a adaptive experiment agreement must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentAgreement) -> list[str]: ...


@dataclass
class AdaptiveExperimentAgreementSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExperimentAgreement) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExperimentAgreementCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentAgreementRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveExperimentAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentAgreementValidator:
    """Runs every rule of a adaptive experiment agreement."""

    rules: list[AdaptiveExperimentAgreementRule]

    def validate(self, item: AdaptiveExperimentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExperimentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_agreement_validator() -> AdaptiveExperimentAgreementValidator:
    return AdaptiveExperimentAgreementValidator(
        rules=[AdaptiveExperimentAgreementSchemaVersionRangeRule(min=3600, max=3600), AdaptiveExperimentAgreementCodeLengthRule(max_length=16), AdaptiveExperimentAgreementRequiredLabelRule(message="adaptive experiment agreement needs an entry")],
    )


class AdaptiveExperimentAgreementStore(Protocol):
    """Keeps adaptive experiment agreements by code."""

    def find(self, code: str) -> AdaptiveExperimentAgreement | None: ...

    def save(self, item: AdaptiveExperimentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExperimentAgreement]: ...


@dataclass
class MemoryAdaptiveExperimentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExperimentAgreement]
    order: list[str]

    def find(self, code: str) -> AdaptiveExperimentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExperimentAgreement) -> None:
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

    def list(self) -> list[AdaptiveExperimentAgreement]:
        out: list[AdaptiveExperimentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_experiment_agreement_store() -> AdaptiveExperimentAgreementStore:
    return MemoryAdaptiveExperimentAgreementStore(items={}, order=[])


@dataclass
class CachedAdaptiveExperimentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExperimentAgreementStore
    entries: dict[str, AdaptiveExperimentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExperimentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExperimentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExperimentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExperimentAgreement]:
        return self.inner.list()


def new_cached_adaptive_experiment_agreement_store(
    inner: MemoryAdaptiveExperimentAgreementStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExperimentAgreementStore:
    return CachedAdaptiveExperimentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExperimentAgreementQuery:
    """Selects adaptive experiment agreements. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExperimentAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExperimentAgreement]) -> list[AdaptiveExperimentAgreement]:
        matched: list[AdaptiveExperimentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_experiment_agreements(
    store: AdaptiveExperimentAgreementStore,
    query: AdaptiveExperimentAgreementQuery,
) -> list[AdaptiveExperimentAgreement]:
    return query.apply(store.list())


@dataclass
class AdaptiveExperimentAgreementManager:
    """Moves adaptive experiment agreements through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExperimentAgreementStore
    validator: AdaptiveExperimentAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExperimentAgreementStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExperimentAgreementStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_adaptive_experiment_agreement_manager(
    store: AdaptiveExperimentAgreementStore,
    clock: Clock,
) -> AdaptiveExperimentAgreementManager:
    return AdaptiveExperimentAgreementManager(
        store=store,
        validator=default_adaptive_experiment_agreement_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_experiment_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_experiment_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_adaptive_experiment_agreement_code(code: str) -> str:
    """Puts a adaptive experiment agreement code in its canonical AEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEA-"):
        return clean
    return f"AEA-{clean.replace(' ', '-')}"
