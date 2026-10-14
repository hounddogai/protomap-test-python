"""Tag policy mappings: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.threshold.classification_metric import ClassificationMetric
from acme_data.domains.catalogops.classification.threshold.legacy_classification_threshold import (
    legacy_classification_threshold_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TagPolicyMappingStatus(StrEnum):
    """Where a tag policy mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TagPolicyMapping:
    """A tag policy mapping as the tag policy team keeps it."""

    code: str
    name: str
    attempts: int
    owner_id: str
    active: bool
    archived: bool
    minimum: float
    status: TagPolicyMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyMappingStatus) -> bool:
        match self.status:
            case TagPolicyMappingStatus.REQUESTED:
                match next_:
                    case TagPolicyMappingStatus.GRANTED:
                        return True
                return False
            case TagPolicyMappingStatus.GRANTED:
                return next_ == TagPolicyMappingStatus.REVOKED or next_ == TagPolicyMappingStatus.EXPIRED
            case TagPolicyMappingStatus.REVOKED:
                match next_:
                    case TagPolicyMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.minimum - float(self.attempts), 2)

    def copy(self) -> TagPolicyMapping:
        return TagPolicyMapping(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            owner_id=self.owner_id,
            active=self.active,
            archived=self.archived,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tag_policy_mapping(code: str, name: str) -> TagPolicyMapping:
    """Starts a tag policy mapping in status requested."""
    return TagPolicyMapping(
        code=code,
        name=name,
        attempts=0,
        owner_id="",
        active=False,
        archived=False,
        minimum=0.0,
        status=TagPolicyMappingStatus.REQUESTED,
    )


class TagPolicyMappingRule(Protocol):
    """A rule a tag policy mapping must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyMapping) -> list[str]: ...


@dataclass
class TagPolicyMappingActiveGuardRule:
    limit: int

    def check(self, item: TagPolicyMapping) -> list[str]:
        if item.active and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while active"]
        return []


@dataclass
class TagPolicyMappingRequiredOwnerIdRule:
    message: str

    def check(self, item: TagPolicyMapping) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyMappingAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: TagPolicyMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is too long"]
        return []


@dataclass
class TagPolicyMappingNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyMappingValidator:
    """Runs every rule of a tag policy mapping."""

    rules: list[TagPolicyMappingRule]

    def validate(self, item: TagPolicyMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_mapping_validator() -> TagPolicyMappingValidator:
    return TagPolicyMappingValidator(
        rules=[TagPolicyMappingActiveGuardRule(limit=64), TagPolicyMappingRequiredOwnerIdRule(message="tag policy mapping needs this field"), TagPolicyMappingAllowedOwnerIdRule(allowed=["primary", "scheduled"]), TagPolicyMappingNameLengthRule(max_length=80)],
    )


class TagPolicyMappingStore(Protocol):
    """Keeps tag policy mappings by code."""

    def find(self, code: str) -> TagPolicyMapping | None: ...

    def save(self, item: TagPolicyMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyMapping]: ...


@dataclass
class MemoryTagPolicyMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyMapping]
    order: list[str]

    def find(self, code: str) -> TagPolicyMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyMapping) -> None:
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

    def list(self) -> list[TagPolicyMapping]:
        out: list[TagPolicyMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_mapping_store() -> TagPolicyMappingStore:
    return MemoryTagPolicyMappingStore(items={}, order=[])


@dataclass
class CachedTagPolicyMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyMappingStore
    entries: dict[str, TagPolicyMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyMapping]:
        return self.inner.list()


def new_cached_tag_policy_mapping_store(
    inner: MemoryTagPolicyMappingStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyMappingStore:
    return CachedTagPolicyMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyMappingQuery:
    """Selects tag policy mappings. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyMapping]) -> list[TagPolicyMapping]:
        matched: list[TagPolicyMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_mappings(store: TagPolicyMappingStore, query: TagPolicyMappingQuery) -> list[TagPolicyMapping]:
    return query.apply(store.list())


def classify_tag_policy_mapping(score: float) -> str:
    """Names the band a tag policy mapping score falls in."""
    if score < 12.3:
        return "minimal"
    if score < 17.0:
        return "low"
    if score < 22.5:
        return "elevated"
    if score < 26.1:
        return "critical"
    return "ok"


def tag_policy_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tag_policy_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_classification_metrics_for_mapping(items: list[ClassificationMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tag_policy_mappings_from_metric(items: list[ClassificationMetric]) -> list[TagPolicyMapping]:
    out: list[TagPolicyMapping] = []
    for item in items:
        derived = new_tag_policy_mapping(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_tag_policy_mapping(item: TagPolicyMapping) -> str:
    return legacy_classification_threshold_bucket(item.adjusted_volume())
