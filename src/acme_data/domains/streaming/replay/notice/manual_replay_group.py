"""Manual replay groups: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_adjustment import (
    PartitionPlanAdjustment,
    normalize_partition_plan_adjustment_code,
)
from acme_data.domains.streaming.topic.group.global_topic_proposal import GlobalTopicProposal
from acme_data.domains.streaming.topic.group.topic_target import normalize_topic_target_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualReplayGroupStatus(StrEnum):
    """Where a manual replay group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualReplayGroup:
    """One manual replay group, with what the planners need to act on it."""

    code: str
    title: str
    approved: bool
    duration_minutes: int
    floor_value: float
    ceiling: float
    feature_name: str
    created_at: int
    checksum: str
    sample_rate: float
    label: str
    status: ManualReplayGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayGroupStatus) -> bool:
        match self.status:
            case ManualReplayGroupStatus.OPEN:
                return next_ == ManualReplayGroupStatus.IN_REVIEW
            case ManualReplayGroupStatus.IN_REVIEW:
                return next_ == ManualReplayGroupStatus.REOPENED or next_ == ManualReplayGroupStatus.ARCHIVED
            case ManualReplayGroupStatus.RESOLVED:
                return next_ == ManualReplayGroupStatus.REOPENED or next_ == ManualReplayGroupStatus.ARCHIVED
            case ManualReplayGroupStatus.REOPENED:
                return next_ == ManualReplayGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualReplayGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'manual replay group'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.floor_value - float(self.created_at), 2)

    def copy(self) -> ManualReplayGroup:
        return ManualReplayGroup(
            code=self.code,
            title=self.title,
            approved=self.approved,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            created_at=self.created_at,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_replay_group(code: str, title: str) -> ManualReplayGroup:
    """Starts a manual replay group in status open."""
    return ManualReplayGroup(
        code=code,
        title=title,
        approved=False,
        duration_minutes=0,
        floor_value=0.0,
        ceiling=0.0,
        feature_name="",
        created_at=0,
        checksum="",
        sample_rate=0.0,
        label="",
        status=ManualReplayGroupStatus.OPEN,
    )


class ManualReplayGroupRule(Protocol):
    """A rule a manual replay group must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayGroup) -> list[str]: ...


@dataclass
class ManualReplayGroupCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualReplayGroup) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ManualReplayGroupCodePrefixRule:
    prefix: str

    def check(self, item: ManualReplayGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualReplayGroupRequiredCodeRule:
    message: str

    def check(self, item: ManualReplayGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayGroupChecksumLengthRule:
    max_length: int

    def check(self, item: ManualReplayGroup) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualReplayGroupValidator:
    """Runs every rule of a manual replay group."""

    rules: list[ManualReplayGroupRule]

    def validate(self, item: ManualReplayGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualReplayGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_group_validator() -> ManualReplayGroupValidator:
    return ManualReplayGroupValidator(
        rules=[ManualReplayGroupCreatedAtRangeRule(min=64, max=86400), ManualReplayGroupCodePrefixRule(prefix="Q"), ManualReplayGroupRequiredCodeRule(message="manual replay group needs an entry"), ManualReplayGroupChecksumLengthRule(max_length=16)],
    )


class ManualReplayGroupStore(Protocol):
    """Keeps manual replay groups by code."""

    def find(self, code: str) -> ManualReplayGroup | None: ...

    def save(self, item: ManualReplayGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayGroup]: ...


@dataclass
class MemoryManualReplayGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayGroup]
    order: list[str]

    def find(self, code: str) -> ManualReplayGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayGroup) -> None:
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

    def list(self) -> list[ManualReplayGroup]:
        out: list[ManualReplayGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_group_store() -> ManualReplayGroupStore:
    return MemoryManualReplayGroupStore(items={}, order=[])


@dataclass
class CachedManualReplayGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayGroupStore
    entries: dict[str, ManualReplayGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayGroup]:
        return self.inner.list()


def new_cached_manual_replay_group_store(
    inner: MemoryManualReplayGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayGroupStore:
    return CachedManualReplayGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualReplayGroupQuery:
    """Selects manual replay groups. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayGroup]) -> list[ManualReplayGroup]:
        matched: list[ManualReplayGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_groups(
    store: ManualReplayGroupStore,
    query: ManualReplayGroupQuery,
) -> list[ManualReplayGroup]:
    return query.apply(store.list())


def manual_replay_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_replay_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_partition_plan_adjustments_for_group(items: list[PartitionPlanAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_manual_replay_groups_from_adjustment(items: list[PartitionPlanAdjustment]) -> list[ManualReplayGroup]:
    out: list[ManualReplayGroup] = []
    for item in items:
        derived = new_manual_replay_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_manual_replay_group(item: ManualReplayGroup) -> str:
    return normalize_partition_plan_adjustment_code(item.code)


def summarize_global_topic_proposals_for_group(items: list[GlobalTopicProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_manual_replay_groups_from_proposal(items: list[GlobalTopicProposal]) -> list[ManualReplayGroup]:
    out: list[ManualReplayGroup] = []
    for item in items:
        derived = new_manual_replay_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_manual_replay_group(item: ManualReplayGroup) -> str:
    return normalize_topic_target_code(item.code)
