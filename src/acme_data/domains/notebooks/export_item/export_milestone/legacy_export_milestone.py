"""Legacy export milestones: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_milestone.fallback_parameter_window import (
    FallbackParameterWindow,
    normalize_fallback_parameter_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class LegacyExportMilestoneStatus(StrEnum):
    """Where a legacy export milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyExportMilestone:
    """One legacy export milestone, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    region: str
    description: str
    amount: float
    status: LegacyExportMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExportMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyExportMilestoneStatus) -> bool:
        match self.status:
            case LegacyExportMilestoneStatus.NEW:
                match next_:
                    case LegacyExportMilestoneStatus.RUNNING | LegacyExportMilestoneStatus.FAILED:
                        return True
                return False
            case LegacyExportMilestoneStatus.QUEUED:
                match next_:
                    case LegacyExportMilestoneStatus.DONE:
                        return True
                return False
            case LegacyExportMilestoneStatus.RUNNING:
                return next_ == LegacyExportMilestoneStatus.DONE or next_ == LegacyExportMilestoneStatus.FAILED
            case LegacyExportMilestoneStatus.DONE:
                match next_:
                    case LegacyExportMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExportMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy export milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> LegacyExportMilestone:
        return LegacyExportMilestone(
            code=self.code,
            title=self.title,
            notes=self.notes,
            region=self.region,
            description=self.description,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_export_milestone(code: str, title: str) -> LegacyExportMilestone:
    """Starts a legacy export milestone in status new."""
    return LegacyExportMilestone(
        code=code,
        title=title,
        notes="",
        region="",
        description="",
        amount=0.0,
        status=LegacyExportMilestoneStatus.NEW,
    )


class LegacyExportMilestoneRule(Protocol):
    """A rule a legacy export milestone must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExportMilestone) -> list[str]: ...


@dataclass
class LegacyExportMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: LegacyExportMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportMilestoneRequiredNotesRule:
    message: str

    def check(self, item: LegacyExportMilestone) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportMilestoneAllowedRegionRule:
    allowed: list[str]

    def check(self, item: LegacyExportMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is above maximum"]
        return []


@dataclass
class LegacyExportMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExportMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExportMilestoneRequiredRegionRule:
    message: str

    def check(self, item: LegacyExportMilestone) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportMilestoneValidator:
    """Runs every rule of a legacy export milestone."""

    rules: list[LegacyExportMilestoneRule]

    def validate(self, item: LegacyExportMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExportMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExportMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_export_milestone_validator() -> LegacyExportMilestoneValidator:
    return LegacyExportMilestoneValidator(
        rules=[LegacyExportMilestoneTitleLengthRule(max_length=86400), LegacyExportMilestoneRequiredNotesRule(message="legacy export milestone needs this field"), LegacyExportMilestoneAllowedRegionRule(allowed=[]), LegacyExportMilestoneCodePrefixRule(prefix="ACM"), LegacyExportMilestoneRequiredRegionRule(message="legacy export milestone needs an entry")],
    )


class LegacyExportMilestoneStore(Protocol):
    """Keeps legacy export milestones by code."""

    def find(self, code: str) -> LegacyExportMilestone | None: ...

    def save(self, item: LegacyExportMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExportMilestone]: ...


@dataclass
class MemoryLegacyExportMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExportMilestone]
    order: list[str]

    def find(self, code: str) -> LegacyExportMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExportMilestone) -> None:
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

    def list(self) -> list[LegacyExportMilestone]:
        out: list[LegacyExportMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_export_milestone_store() -> LegacyExportMilestoneStore:
    return MemoryLegacyExportMilestoneStore(items={}, order=[])


@dataclass
class CachedLegacyExportMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExportMilestoneStore
    entries: dict[str, LegacyExportMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExportMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExportMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExportMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExportMilestone]:
        return self.inner.list()


def new_cached_legacy_export_milestone_store(
    inner: MemoryLegacyExportMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LegacyExportMilestoneStore:
    return CachedLegacyExportMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExportMilestoneQuery:
    """Selects legacy export milestones. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExportMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExportMilestone]) -> list[LegacyExportMilestone]:
        matched: list[LegacyExportMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_export_milestones(
    store: LegacyExportMilestoneStore,
    query: LegacyExportMilestoneQuery,
) -> list[LegacyExportMilestone]:
    return query.apply(store.list())


def legacy_export_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_legacy_export_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_parameter_windows_for_milestone(items: list[FallbackParameterWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_legacy_export_milestones_from_window(
    items: list[FallbackParameterWindow],
) -> list[LegacyExportMilestone]:
    out: list[LegacyExportMilestone] = []
    for item in items:
        derived = new_legacy_export_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_legacy_export_milestone(item: LegacyExportMilestone) -> str:
    return normalize_fallback_parameter_window_code(item.code)
