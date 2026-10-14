"""Adaptive purpose preferences: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class AdaptivePurposePreferenceStatus(StrEnum):
    """Where a adaptive purpose preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptivePurposePreference:
    """A adaptive purpose preference. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    checksum: str
    tags: list[str]
    region: str
    threshold: float
    attributes: dict[str, str]
    status: AdaptivePurposePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePurposePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptivePurposePreferenceStatus) -> bool:
        match self.status:
            case AdaptivePurposePreferenceStatus.OPEN:
                match next_:
                    case AdaptivePurposePreferenceStatus.ARCHIVED:
                        return True
                return False
            case AdaptivePurposePreferenceStatus.IN_REVIEW:
                match next_:
                    case AdaptivePurposePreferenceStatus.REOPENED:
                        return True
                return False
            case AdaptivePurposePreferenceStatus.RESOLVED:
                match next_:
                    case AdaptivePurposePreferenceStatus.REOPENED | AdaptivePurposePreferenceStatus.ARCHIVED:
                        return True
                return False
            case AdaptivePurposePreferenceStatus.REOPENED:
                match next_:
                    case AdaptivePurposePreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptivePurposePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive purpose preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(self.cost * self.threshold, 2)

    def copy(self) -> AdaptivePurposePreference:
        return AdaptivePurposePreference(
            code=self.code,
            label=self.label,
            cost=self.cost,
            checksum=self.checksum,
            tags=self.tags,
            region=self.region,
            threshold=self.threshold,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_purpose_preference(code: str, label: str) -> AdaptivePurposePreference:
    """Starts a adaptive purpose preference in status open."""
    return AdaptivePurposePreference(
        code=code,
        label=label,
        cost=0.0,
        checksum="",
        tags=[],
        region="",
        threshold=0.0,
        attributes={},
        status=AdaptivePurposePreferenceStatus.OPEN,
    )


class AdaptivePurposePreferenceRule(Protocol):
    """A rule a adaptive purpose preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePurposePreference) -> list[str]: ...


@dataclass
class AdaptivePurposePreferenceRequiredChecksumRule:
    message: str

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePurposePreferenceRequiredRegionRule:
    message: str

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePurposePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePurposePreferenceThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AdaptivePurposePreferenceCostRangeRule:
    min: float
    max: float

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class AdaptivePurposePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptivePurposePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptivePurposePreferenceValidator:
    """Runs every rule of a adaptive purpose preference."""

    rules: list[AdaptivePurposePreferenceRule]

    def validate(self, item: AdaptivePurposePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptivePurposePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePurposePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_purpose_preference_validator() -> AdaptivePurposePreferenceValidator:
    return AdaptivePurposePreferenceValidator(
        rules=[AdaptivePurposePreferenceRequiredChecksumRule(message="adaptive purpose preference needs a value"), AdaptivePurposePreferenceRequiredRegionRule(message="adaptive purpose preference needs an entry"), AdaptivePurposePreferenceCodeLengthRule(max_length=80), AdaptivePurposePreferenceThresholdRangeRule(min=5.2, max=3919.7), AdaptivePurposePreferenceCostRangeRule(min=0.7, max=441.2), AdaptivePurposePreferenceCodePrefixRule(prefix="REF")],
    )


class AdaptivePurposePreferenceStore(Protocol):
    """Keeps adaptive purpose preferences by code."""

    def find(self, code: str) -> AdaptivePurposePreference | None: ...

    def save(self, item: AdaptivePurposePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptivePurposePreference]: ...


@dataclass
class MemoryAdaptivePurposePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptivePurposePreference]
    order: list[str]

    def find(self, code: str) -> AdaptivePurposePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptivePurposePreference) -> None:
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

    def list(self) -> list[AdaptivePurposePreference]:
        out: list[AdaptivePurposePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_purpose_preference_store() -> AdaptivePurposePreferenceStore:
    return MemoryAdaptivePurposePreferenceStore(items={}, order=[])


@dataclass
class CachedAdaptivePurposePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptivePurposePreferenceStore
    entries: dict[str, AdaptivePurposePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptivePurposePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptivePurposePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptivePurposePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptivePurposePreference]:
        return self.inner.list()


def new_cached_adaptive_purpose_preference_store(
    inner: MemoryAdaptivePurposePreferenceStore,
    ttl: int,
    clock: Clock,
) -> AdaptivePurposePreferenceStore:
    return CachedAdaptivePurposePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptivePurposePreferenceQuery:
    """Selects adaptive purpose preferences. Empty fields match all."""

    region: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptivePurposePreference) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptivePurposePreference]) -> list[AdaptivePurposePreference]:
        matched: list[AdaptivePurposePreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_purpose_preferences(
    store: AdaptivePurposePreferenceStore,
    query: AdaptivePurposePreferenceQuery,
) -> list[AdaptivePurposePreference]:
    return query.apply(store.list())


@dataclass
class AdaptivePurposePreferenceCoordinator:
    """Moves adaptive purpose preferences through their life cycle and keeps a journal of what it did."""

    store: AdaptivePurposePreferenceStore
    validator: AdaptivePurposePreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive purpose preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptivePurposePreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive purpose preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptivePurposePreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_adaptive_purpose_preference_coordinator(
    store: AdaptivePurposePreferenceStore,
    clock: Clock,
) -> AdaptivePurposePreferenceCoordinator:
    return AdaptivePurposePreferenceCoordinator(
        store=store,
        validator=default_adaptive_purpose_preference_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_purpose_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63617.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63617.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_purpose_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
