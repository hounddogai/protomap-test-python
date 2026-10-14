"""Batched join path schedules: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.checkpoint.legacy_query_plan_target import (
    classify_legacy_query_plan_target,
)
from acme_data.domains.semantic.query_plan.checkpoint.seasonal_query_plan_agreement import (
    SeasonalQueryPlanAgreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedJoinPathScheduleStatus(StrEnum):
    """Where a batched join path schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedJoinPathSchedule:
    """One batched join path schedule, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    reviewer: str
    column: str
    contact_email: str
    phone: str
    starts_at: int
    sequence: int
    checksum: str
    status: BatchedJoinPathScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedJoinPathScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedJoinPathScheduleStatus) -> bool:
        match self.status:
            case BatchedJoinPathScheduleStatus.PROPOSED:
                match next_:
                    case BatchedJoinPathScheduleStatus.APPROVED:
                        return True
                return False
            case BatchedJoinPathScheduleStatus.APPROVED:
                return next_ == BatchedJoinPathScheduleStatus.REJECTED or next_ == BatchedJoinPathScheduleStatus.WITHDRAWN
            case BatchedJoinPathScheduleStatus.REJECTED:
                match next_:
                    case BatchedJoinPathScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedJoinPathScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched join path schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) + float(self.sequence), 2)

    def copy(self) -> BatchedJoinPathSchedule:
        return BatchedJoinPathSchedule(
            code=self.code,
            label=self.label,
            margin=self.margin,
            reviewer=self.reviewer,
            column=self.column,
            contact_email=self.contact_email,
            phone=self.phone,
            starts_at=self.starts_at,
            sequence=self.sequence,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_join_path_schedule(code: str, label: str) -> BatchedJoinPathSchedule:
    """Starts a batched join path schedule in status proposed."""
    return BatchedJoinPathSchedule(
        code=code,
        label=label,
        margin=0.0,
        reviewer="",
        column="",
        contact_email="",
        phone="",
        starts_at=0,
        sequence=0,
        checksum="",
        status=BatchedJoinPathScheduleStatus.PROPOSED,
    )


class BatchedJoinPathScheduleRule(Protocol):
    """A rule a batched join path schedule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedJoinPathSchedule) -> list[str]: ...


@dataclass
class BatchedJoinPathScheduleRequiredLabelRule:
    message: str

    def check(self, item: BatchedJoinPathSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathScheduleRequiredCodeRule:
    message: str

    def check(self, item: BatchedJoinPathSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathScheduleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathScheduleValidator:
    """Runs every rule of a batched join path schedule."""

    rules: list[BatchedJoinPathScheduleRule]

    def validate(self, item: BatchedJoinPathSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedJoinPathSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedJoinPathSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_join_path_schedule_validator() -> BatchedJoinPathScheduleValidator:
    return BatchedJoinPathScheduleValidator(
        rules=[BatchedJoinPathScheduleRequiredLabelRule(message="batched join path schedule needs this field"), BatchedJoinPathScheduleRequiredCodeRule(message="batched join path schedule needs an entry"), BatchedJoinPathScheduleLabelLengthRule(max_length=80)],
    )


class BatchedJoinPathScheduleStore(Protocol):
    """Keeps batched join path schedules by code."""

    def find(self, code: str) -> BatchedJoinPathSchedule | None: ...

    def save(self, item: BatchedJoinPathSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedJoinPathSchedule]: ...


@dataclass
class MemoryBatchedJoinPathScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedJoinPathSchedule]
    order: list[str]

    def find(self, code: str) -> BatchedJoinPathSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedJoinPathSchedule) -> None:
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

    def list(self) -> list[BatchedJoinPathSchedule]:
        out: list[BatchedJoinPathSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_join_path_schedule_store() -> BatchedJoinPathScheduleStore:
    return MemoryBatchedJoinPathScheduleStore(items={}, order=[])


@dataclass
class CachedBatchedJoinPathScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedJoinPathScheduleStore
    entries: dict[str, BatchedJoinPathSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedJoinPathSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedJoinPathSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedJoinPathSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedJoinPathSchedule]:
        return self.inner.list()


def new_cached_batched_join_path_schedule_store(
    inner: MemoryBatchedJoinPathScheduleStore,
    ttl: int,
    clock: Clock,
) -> BatchedJoinPathScheduleStore:
    return CachedBatchedJoinPathScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedJoinPathScheduleQuery:
    """Selects batched join path schedules. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedJoinPathSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedJoinPathSchedule]) -> list[BatchedJoinPathSchedule]:
        matched: list[BatchedJoinPathSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_join_path_schedules(
    store: BatchedJoinPathScheduleStore,
    query: BatchedJoinPathScheduleQuery,
) -> list[BatchedJoinPathSchedule]:
    return query.apply(store.list())


@dataclass
class BatchedJoinPathScheduleView:
    """How screens and exports show a batched join path schedule."""

    code: str
    label: str
    margin_text: str
    reviewer: str
    column: str
    contact_email: str
    phone: str
    starts_at_text: str
    sequence: str
    checksum_text: str
    status_label: str


def to_batched_join_path_schedule_view(item: BatchedJoinPathSchedule) -> BatchedJoinPathScheduleView:
    return BatchedJoinPathScheduleView(
        code=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        reviewer=item.reviewer,
        column=item.column,
        contact_email=item.contact_email,
        phone=truncate(item.phone, 64),
        starts_at_text=str(item.starts_at),
        sequence=str(item.sequence),
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_batched_join_path_schedule_views(items: list[BatchedJoinPathSchedule]) -> list[BatchedJoinPathScheduleView]:
    views: list[BatchedJoinPathScheduleView] = []
    for item in items:
        views.append(to_batched_join_path_schedule_view(item))
    return views


def sum_batched_join_path_schedule_view(view: BatchedJoinPathScheduleView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_sequence = int(view.sequence)
    return parsed_margin + float(parsed_starts_at) + float(parsed_sequence)


def batched_join_path_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_batched_join_path_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-join-path-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_batched_join_path_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_join_path_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_query_plan_agreements_for_schedule(
    items: list[SeasonalQueryPlanAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_batched_join_path_schedules_from_agreement(
    items: list[SeasonalQueryPlanAgreement],
) -> list[BatchedJoinPathSchedule]:
    out: list[BatchedJoinPathSchedule] = []
    for item in items:
        derived = new_batched_join_path_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_batched_join_path_schedule(item: BatchedJoinPathSchedule) -> str:
    return classify_legacy_query_plan_target(item.weighted_volume())
