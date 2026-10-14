"""Fallback glossary term mappings: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.targets.fallback_tag_policy_target import (
    FallbackTagPolicyTarget,
    classify_fallback_tag_policy_target,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackGlossaryTermMappingStatus(StrEnum):
    """Where a fallback glossary term mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackGlossaryTermMapping:
    """A fallback glossary term mapping as the glossary term team keeps it."""

    code: str
    label: str
    feature_name: str
    drift: float
    priority: int
    job_id: str
    ratio: float
    updated_at: int
    capacity: int
    unit: str
    quantity: int
    status: FallbackGlossaryTermMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermMappingStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermMappingStatus.PROPOSED:
                return next_ == FallbackGlossaryTermMappingStatus.REJECTED or next_ == FallbackGlossaryTermMappingStatus.WITHDRAWN
            case FallbackGlossaryTermMappingStatus.APPROVED:
                return next_ == FallbackGlossaryTermMappingStatus.WITHDRAWN
            case FallbackGlossaryTermMappingStatus.REJECTED:
                return next_ == FallbackGlossaryTermMappingStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackGlossaryTermMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback glossary term mapping'} {self.code}"

    def net_total(self) -> float:
        return round(self.drift + self.ratio, 2)

    def copy(self) -> FallbackGlossaryTermMapping:
        return FallbackGlossaryTermMapping(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            drift=self.drift,
            priority=self.priority,
            job_id=self.job_id,
            ratio=self.ratio,
            updated_at=self.updated_at,
            capacity=self.capacity,
            unit=self.unit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_glossary_term_mapping(code: str, label: str) -> FallbackGlossaryTermMapping:
    """Starts a fallback glossary term mapping in status proposed."""
    return FallbackGlossaryTermMapping(
        code=code,
        label=label,
        feature_name="",
        drift=0.0,
        priority=0,
        job_id="",
        ratio=0.0,
        updated_at=0,
        capacity=0,
        unit="",
        quantity=0,
        status=FallbackGlossaryTermMappingStatus.PROPOSED,
    )


class FallbackGlossaryTermMappingRule(Protocol):
    """A rule a fallback glossary term mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]: ...


@dataclass
class FallbackGlossaryTermMappingCodePrefixRule:
    prefix: str

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackGlossaryTermMappingRequiredCodeRule:
    message: str

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermMappingUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackGlossaryTermMappingRequiredLabelRule:
    message: str

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackGlossaryTermMappingFeatureNameLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermMappingJobIdLengthRule:
    max_length: int

    def check(self, item: FallbackGlossaryTermMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackGlossaryTermMappingValidator:
    """Runs every rule of a fallback glossary term mapping."""

    rules: list[FallbackGlossaryTermMappingRule]

    def validate(self, item: FallbackGlossaryTermMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackGlossaryTermMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackGlossaryTermMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_glossary_term_mapping_validator() -> FallbackGlossaryTermMappingValidator:
    return FallbackGlossaryTermMappingValidator(
        rules=[FallbackGlossaryTermMappingCodePrefixRule(prefix="REF"), FallbackGlossaryTermMappingRequiredCodeRule(message="fallback glossary term mapping needs an entry"), FallbackGlossaryTermMappingUpdatedAtRangeRule(min=16, max=255), FallbackGlossaryTermMappingRequiredLabelRule(message="fallback glossary term mapping needs this field"), FallbackGlossaryTermMappingFeatureNameLengthRule(max_length=80), FallbackGlossaryTermMappingJobIdLengthRule(max_length=64)],
    )


class FallbackGlossaryTermMappingStore(Protocol):
    """Keeps fallback glossary term mappings by code."""

    def find(self, code: str) -> FallbackGlossaryTermMapping | None: ...

    def save(self, item: FallbackGlossaryTermMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackGlossaryTermMapping]: ...


@dataclass
class MemoryFallbackGlossaryTermMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackGlossaryTermMapping]
    order: list[str]

    def find(self, code: str) -> FallbackGlossaryTermMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackGlossaryTermMapping) -> None:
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

    def list(self) -> list[FallbackGlossaryTermMapping]:
        out: list[FallbackGlossaryTermMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_glossary_term_mapping_store() -> FallbackGlossaryTermMappingStore:
    return MemoryFallbackGlossaryTermMappingStore(items={}, order=[])


@dataclass
class CachedFallbackGlossaryTermMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackGlossaryTermMappingStore
    entries: dict[str, FallbackGlossaryTermMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackGlossaryTermMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackGlossaryTermMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackGlossaryTermMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackGlossaryTermMapping]:
        return self.inner.list()


def new_cached_fallback_glossary_term_mapping_store(
    inner: MemoryFallbackGlossaryTermMappingStore,
    ttl: int,
    clock: Clock,
) -> FallbackGlossaryTermMappingStore:
    return CachedFallbackGlossaryTermMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackGlossaryTermMappingQuery:
    """Selects fallback glossary term mappings. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackGlossaryTermMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackGlossaryTermMapping]) -> list[FallbackGlossaryTermMapping]:
        matched: list[FallbackGlossaryTermMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_glossary_term_mappings(
    store: FallbackGlossaryTermMappingStore,
    query: FallbackGlossaryTermMappingQuery,
) -> list[FallbackGlossaryTermMapping]:
    return query.apply(store.list())


@dataclass
class FallbackGlossaryTermMappingReport:
    """Totals of fallback glossary term mappings by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_glossary_term_mapping_report(
    title: str,
    items: list[FallbackGlossaryTermMapping],
    clock: Clock,
) -> FallbackGlossaryTermMappingReport:
    groups: dict[str, list[FallbackGlossaryTermMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackGlossaryTermMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return FallbackGlossaryTermMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackGlossaryTermMappingManager:
    """Moves fallback glossary term mappings through their life cycle and keeps a journal of what it did."""

    store: FallbackGlossaryTermMappingStore
    validator: FallbackGlossaryTermMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback glossary term mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackGlossaryTermMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback glossary term mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackGlossaryTermMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_glossary_term_mapping_manager(
    store: FallbackGlossaryTermMappingStore,
    clock: Clock,
) -> FallbackGlossaryTermMappingManager:
    return FallbackGlossaryTermMappingManager(
        store=store,
        validator=default_fallback_glossary_term_mapping_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_glossary_term_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-glossary-term-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_glossary_term_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_glossary_term_mapping(score: float) -> str:
    """Names the band a fallback glossary term mapping score falls in."""
    if score < 11.6:
        return "high"
    if score < 69.3:
        return "critical"
    return "minimal"


def summarize_fallback_tag_policy_targets_for_mapping(items: list[FallbackTagPolicyTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_fallback_glossary_term_mappings_from_target(
    items: list[FallbackTagPolicyTarget],
) -> list[FallbackGlossaryTermMapping]:
    out: list[FallbackGlossaryTermMapping] = []
    for item in items:
        derived = new_fallback_glossary_term_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_fallback_glossary_term_mapping(item: FallbackGlossaryTermMapping) -> str:
    return classify_fallback_tag_policy_target(item.net_total())
