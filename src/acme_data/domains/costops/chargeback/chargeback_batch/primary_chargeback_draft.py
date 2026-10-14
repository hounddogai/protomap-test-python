"""Primary chargeback drafts: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.mapping.tiered_storage_tier_mapping import (
    TieredStorageTierMapping,
    normalize_tiered_storage_tier_mapping_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PrimaryChargebackDraftStatus(StrEnum):
    """Where a primary chargeback draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryChargebackDraft:
    """The record of a primary chargeback draft and its current status."""

    code: str
    name: str
    owner_id: str
    budget: float
    grace_days: int
    discount: float
    external_ref: str
    model_id: str
    score: float
    segment: str
    status: PrimaryChargebackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryChargebackDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryChargebackDraftStatus) -> bool:
        match self.status:
            case PrimaryChargebackDraftStatus.PROPOSED:
                return next_ == PrimaryChargebackDraftStatus.APPROVED or next_ == PrimaryChargebackDraftStatus.WITHDRAWN
            case PrimaryChargebackDraftStatus.APPROVED:
                return next_ == PrimaryChargebackDraftStatus.REJECTED or next_ == PrimaryChargebackDraftStatus.WITHDRAWN
            case PrimaryChargebackDraftStatus.REJECTED:
                match next_:
                    case PrimaryChargebackDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryChargebackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary chargeback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary chargeback draft'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) - self.score, 2)

    def copy(self) -> PrimaryChargebackDraft:
        return PrimaryChargebackDraft(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            budget=self.budget,
            grace_days=self.grace_days,
            discount=self.discount,
            external_ref=self.external_ref,
            model_id=self.model_id,
            score=self.score,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_chargeback_draft(code: str, name: str) -> PrimaryChargebackDraft:
    """Starts a primary chargeback draft in status proposed."""
    return PrimaryChargebackDraft(
        code=code,
        name=name,
        owner_id="",
        budget=0.0,
        grace_days=0,
        discount=0.0,
        external_ref="",
        model_id="",
        score=0.0,
        segment="",
        status=PrimaryChargebackDraftStatus.PROPOSED,
    )


class PrimaryChargebackDraftRule(Protocol):
    """A rule a primary chargeback draft must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryChargebackDraft) -> list[str]: ...


@dataclass
class PrimaryChargebackDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: PrimaryChargebackDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryChargebackDraftScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryChargebackDraft) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryChargebackDraftRequiredNameRule:
    message: str

    def check(self, item: PrimaryChargebackDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryChargebackDraftValidator:
    """Runs every rule of a primary chargeback draft."""

    rules: list[PrimaryChargebackDraftRule]

    def validate(self, item: PrimaryChargebackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryChargebackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryChargebackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_chargeback_draft_validator() -> PrimaryChargebackDraftValidator:
    return PrimaryChargebackDraftValidator(
        rules=[PrimaryChargebackDraftExternalRefLengthRule(max_length=80), PrimaryChargebackDraftScoreRangeRule(min=5.8, max=2114.9), PrimaryChargebackDraftRequiredNameRule(message="primary chargeback draft needs a value")],
    )


class PrimaryChargebackDraftStore(Protocol):
    """Keeps primary chargeback drafts by code."""

    def find(self, code: str) -> PrimaryChargebackDraft | None: ...

    def save(self, item: PrimaryChargebackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryChargebackDraft]: ...


@dataclass
class MemoryPrimaryChargebackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryChargebackDraft]
    order: list[str]

    def find(self, code: str) -> PrimaryChargebackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryChargebackDraft) -> None:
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

    def list(self) -> list[PrimaryChargebackDraft]:
        out: list[PrimaryChargebackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_chargeback_draft_store() -> PrimaryChargebackDraftStore:
    return MemoryPrimaryChargebackDraftStore(items={}, order=[])


@dataclass
class CachedPrimaryChargebackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryChargebackDraftStore
    entries: dict[str, PrimaryChargebackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryChargebackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryChargebackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryChargebackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryChargebackDraft]:
        return self.inner.list()


def new_cached_primary_chargeback_draft_store(
    inner: MemoryPrimaryChargebackDraftStore,
    ttl: int,
    clock: Clock,
) -> PrimaryChargebackDraftStore:
    return CachedPrimaryChargebackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryChargebackDraftQuery:
    """Selects primary chargeback drafts. Empty fields match all."""

    segment: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryChargebackDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryChargebackDraft]) -> list[PrimaryChargebackDraft]:
        matched: list[PrimaryChargebackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_chargeback_drafts(
    store: PrimaryChargebackDraftStore,
    query: PrimaryChargebackDraftQuery,
) -> list[PrimaryChargebackDraft]:
    return query.apply(store.list())


def classify_primary_chargeback_draft(score: float) -> str:
    """Names the band a primary chargeback draft score falls in."""
    if score < 36.1:
        return "critical"
    if score < 60.9:
        return "watch"
    if score < 84.8:
        return "elevated"
    return "high"


def merge_primary_chargeback_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_storage_tier_mappings_for_draft(items: list[TieredStorageTierMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_primary_chargeback_drafts_from_mapping(
    items: list[TieredStorageTierMapping],
) -> list[PrimaryChargebackDraft]:
    out: list[PrimaryChargebackDraft] = []
    for item in items:
        derived = new_primary_chargeback_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_primary_chargeback_draft(item: PrimaryChargebackDraft) -> str:
    return normalize_tiered_storage_tier_mapping_code(item.code)
