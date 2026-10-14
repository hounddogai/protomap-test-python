"""Masking rule drafts: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rollup.access_request_profile import AccessRequestProfile
from acme_data.domains.governance.access_request.rollup.lenient_access_request_entry import (
    normalize_lenient_access_request_entry_code,
)
from acme_data.domains.governance.audit.rollup.batched_audit_reservation import BatchedAuditReservation
from acme_data.domains.governance.audit.rollup.capped_audit_rollup import capped_audit_rollup_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MaskingRuleDraftStatus(StrEnum):
    """Where a masking rule draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MaskingRuleDraft:
    """The record of a masking rule draft and its current status."""

    code: str
    name: str
    updated_at: int
    revision: int
    tags: list[str]
    archived: bool
    starts_at: int
    category: str
    status: MaskingRuleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleDraftStatus) -> bool:
        match self.status:
            case MaskingRuleDraftStatus.PLANNED:
                return next_ == MaskingRuleDraftStatus.COMPLETED
            case MaskingRuleDraftStatus.SCHEDULED:
                match next_:
                    case MaskingRuleDraftStatus.IN_PROGRESS | MaskingRuleDraftStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleDraftStatus.IN_PROGRESS:
                match next_:
                    case MaskingRuleDraftStatus.CANCELLED:
                        return True
                return False
            case MaskingRuleDraftStatus.COMPLETED:
                match next_:
                    case MaskingRuleDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'masking rule draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.updated_at) * float(self.revision), 2)

    def copy(self) -> MaskingRuleDraft:
        return MaskingRuleDraft(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            revision=self.revision,
            tags=self.tags,
            archived=self.archived,
            starts_at=self.starts_at,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_masking_rule_draft(code: str, name: str) -> MaskingRuleDraft:
    """Starts a masking rule draft in status planned."""
    return MaskingRuleDraft(
        code=code,
        name=name,
        updated_at=0,
        revision=0,
        tags=[],
        archived=False,
        starts_at=0,
        category="",
        status=MaskingRuleDraftStatus.PLANNED,
    )


class MaskingRuleDraftRule(Protocol):
    """A rule a masking rule draft must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleDraft) -> list[str]: ...


@dataclass
class MaskingRuleDraftArchivedGuardRule:
    limit: int

    def check(self, item: MaskingRuleDraft) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class MaskingRuleDraftNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: MaskingRuleDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class MaskingRuleDraftValidator:
    """Runs every rule of a masking rule draft."""

    rules: list[MaskingRuleDraftRule]

    def validate(self, item: MaskingRuleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_draft_validator() -> MaskingRuleDraftValidator:
    return MaskingRuleDraftValidator(
        rules=[MaskingRuleDraftArchivedGuardRule(limit=16), MaskingRuleDraftNameLengthRule(max_length=1000), MaskingRuleDraftAllowedNameRule(allowed=[])],
    )


class MaskingRuleDraftStore(Protocol):
    """Keeps masking rule drafts by code."""

    def find(self, code: str) -> MaskingRuleDraft | None: ...

    def save(self, item: MaskingRuleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleDraft]: ...


@dataclass
class MemoryMaskingRuleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleDraft]
    order: list[str]

    def find(self, code: str) -> MaskingRuleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleDraft) -> None:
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

    def list(self) -> list[MaskingRuleDraft]:
        out: list[MaskingRuleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_draft_store() -> MaskingRuleDraftStore:
    return MemoryMaskingRuleDraftStore(items={}, order=[])


@dataclass
class CachedMaskingRuleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleDraftStore
    entries: dict[str, MaskingRuleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleDraft]:
        return self.inner.list()


def new_cached_masking_rule_draft_store(
    inner: MemoryMaskingRuleDraftStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleDraftStore:
    return CachedMaskingRuleDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleDraftQuery:
    """Selects masking rule drafts. Empty fields match all."""

    category: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleDraft]) -> list[MaskingRuleDraft]:
        matched: list[MaskingRuleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_drafts(store: MaskingRuleDraftStore, query: MaskingRuleDraftQuery) -> list[MaskingRuleDraft]:
    return query.apply(store.list())


class MaskingRuleDraftModifier(Protocol):
    """One step of the masking rule draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleDraft, value: float) -> float: ...


@dataclass
class CategoryMaskingRuleDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MaskingRuleDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMaskingRuleDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMaskingRuleDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMaskingRuleDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMaskingRuleDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRuleDraftEngine:
    """Runs the masking rule draft steps in order and keeps a trace of each."""

    steps: list[MaskingRuleDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleDraft) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_draft_engine(flags: Registry) -> MaskingRuleDraftEngine:
    return MaskingRuleDraftEngine(
        steps=[CategoryMaskingRuleDraftAdjuster(factors={"west": 1.23, "east": 1.15, "central": 1.13}), CapMaskingRuleDraftAdjuster(cap=43570.0), MinimumMaskingRuleDraftAdjuster(minimum=30.5), FlaggedMaskingRuleDraftAdjuster(flags=flags, flag="masking-rule-draft-manual", percent=-2.3), RoundingMaskingRuleDraftAdjuster(step=0.05)],
        trace=[],
        floor=2.5,
        ceiling=39663.7,
    )


def masking_rule_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_masking_rule_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_audit_reservations_for_draft(items: list[BatchedAuditReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_masking_rule_drafts_from_reservation(items: list[BatchedAuditReservation]) -> list[MaskingRuleDraft]:
    out: list[MaskingRuleDraft] = []
    for item in items:
        derived = new_masking_rule_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_masking_rule_draft(item: MaskingRuleDraft) -> float:
    return capped_audit_rollup_weight(2, True)


def summarize_access_request_profiles_for_draft(items: list[AccessRequestProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_masking_rule_drafts_from_profile(items: list[AccessRequestProfile]) -> list[MaskingRuleDraft]:
    out: list[MaskingRuleDraft] = []
    for item in items:
        derived = new_masking_rule_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_masking_rule_draft(item: MaskingRuleDraft) -> str:
    return normalize_lenient_access_request_entry_code(item.code)
