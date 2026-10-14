"""Manual access request groups: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.estimate.access_request_estimate import (
    normalize_access_request_estimate_code,
)
from acme_data.domains.governance.access_request.estimate.pending_access_request_variance import (
    PendingAccessRequestVariance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualAccessRequestGroupStatus(StrEnum):
    """Where a manual access request group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualAccessRequestGroup:
    """The record of a manual access request group and its current status."""

    code: str
    label: str
    region: str
    ceiling: float
    minimum: float
    timezone: str
    status: ManualAccessRequestGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAccessRequestGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualAccessRequestGroupStatus) -> bool:
        match self.status:
            case ManualAccessRequestGroupStatus.PLANNED:
                return next_ == ManualAccessRequestGroupStatus.IN_PROGRESS
            case ManualAccessRequestGroupStatus.SCHEDULED:
                return next_ == ManualAccessRequestGroupStatus.COMPLETED or next_ == ManualAccessRequestGroupStatus.CANCELLED
            case ManualAccessRequestGroupStatus.IN_PROGRESS:
                return next_ == ManualAccessRequestGroupStatus.COMPLETED or next_ == ManualAccessRequestGroupStatus.CANCELLED
            case ManualAccessRequestGroupStatus.COMPLETED:
                match next_:
                    case ManualAccessRequestGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAccessRequestGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual access request group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(self.minimum + self.ceiling, 2)

    def copy(self) -> ManualAccessRequestGroup:
        return ManualAccessRequestGroup(
            code=self.code,
            label=self.label,
            region=self.region,
            ceiling=self.ceiling,
            minimum=self.minimum,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_access_request_group(code: str, label: str) -> ManualAccessRequestGroup:
    """Starts a manual access request group in status planned."""
    return ManualAccessRequestGroup(
        code=code,
        label=label,
        region="",
        ceiling=0.0,
        minimum=0.0,
        timezone="",
        status=ManualAccessRequestGroupStatus.PLANNED,
    )


class ManualAccessRequestGroupRule(Protocol):
    """A rule a manual access request group must pass. Check returns its problems, or none."""

    def check(self, item: ManualAccessRequestGroup) -> list[str]: ...


@dataclass
class ManualAccessRequestGroupCodePrefixRule:
    prefix: str

    def check(self, item: ManualAccessRequestGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAccessRequestGroupCodeLengthRule:
    max_length: int

    def check(self, item: ManualAccessRequestGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAccessRequestGroupRequiredTimezoneRule:
    message: str

    def check(self, item: ManualAccessRequestGroup) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestGroupValidator:
    """Runs every rule of a manual access request group."""

    rules: list[ManualAccessRequestGroupRule]

    def validate(self, item: ManualAccessRequestGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAccessRequestGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAccessRequestGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_access_request_group_validator() -> ManualAccessRequestGroupValidator:
    return ManualAccessRequestGroupValidator(
        rules=[ManualAccessRequestGroupCodePrefixRule(prefix="Q"), ManualAccessRequestGroupCodeLengthRule(max_length=32), ManualAccessRequestGroupRequiredTimezoneRule(message="manual access request group needs a value")],
    )


class ManualAccessRequestGroupStore(Protocol):
    """Keeps manual access request groups by code."""

    def find(self, code: str) -> ManualAccessRequestGroup | None: ...

    def save(self, item: ManualAccessRequestGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAccessRequestGroup]: ...


@dataclass
class MemoryManualAccessRequestGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAccessRequestGroup]
    order: list[str]

    def find(self, code: str) -> ManualAccessRequestGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAccessRequestGroup) -> None:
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

    def list(self) -> list[ManualAccessRequestGroup]:
        out: list[ManualAccessRequestGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_access_request_group_store() -> ManualAccessRequestGroupStore:
    return MemoryManualAccessRequestGroupStore(items={}, order=[])


@dataclass
class CachedManualAccessRequestGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAccessRequestGroupStore
    entries: dict[str, ManualAccessRequestGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAccessRequestGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAccessRequestGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAccessRequestGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAccessRequestGroup]:
        return self.inner.list()


def new_cached_manual_access_request_group_store(
    inner: MemoryManualAccessRequestGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualAccessRequestGroupStore:
    return CachedManualAccessRequestGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAccessRequestGroupQuery:
    """Selects manual access request groups. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAccessRequestGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAccessRequestGroup]) -> list[ManualAccessRequestGroup]:
        matched: list[ManualAccessRequestGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_access_request_groups(
    store: ManualAccessRequestGroupStore,
    query: ManualAccessRequestGroupQuery,
) -> list[ManualAccessRequestGroup]:
    return query.apply(store.list())


@dataclass
class ManualAccessRequestGroupView:
    """How screens and exports show a manual access request group."""

    code: str
    label_text: str
    region: str
    ceiling_text: str
    minimum_text: str
    timezone: str
    status_label: str


def to_manual_access_request_group_view(item: ManualAccessRequestGroup) -> ManualAccessRequestGroupView:
    return ManualAccessRequestGroupView(
        code=item.code,
        label_text=item.label,
        region=item.region,
        ceiling_text=format(item.ceiling, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_access_request_group_views(
    items: list[ManualAccessRequestGroup],
) -> list[ManualAccessRequestGroupView]:
    views: list[ManualAccessRequestGroupView] = []
    for item in items:
        views.append(to_manual_access_request_group_view(item))
    return views


def sum_manual_access_request_group_view(view: ManualAccessRequestGroupView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_minimum = float(view.minimum_text)
    return parsed_ceiling + parsed_minimum


@dataclass
class ManualAccessRequestGroupManager:
    """Moves manual access request groups through their life cycle and keeps a journal of what it did."""

    store: ManualAccessRequestGroupStore
    validator: ManualAccessRequestGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAccessRequestGroupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAccessRequestGroupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_manual_access_request_group_manager(
    store: ManualAccessRequestGroupStore,
    clock: Clock,
) -> ManualAccessRequestGroupManager:
    return ManualAccessRequestGroupManager(
        store=store,
        validator=default_manual_access_request_group_validator(),
        clock=clock,
        journal=[],
    )


def normalize_manual_access_request_group_code(code: str) -> str:
    """Puts a manual access request group code in its canonical MARG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MARG-"):
        return clean
    return f"MARG-{clean.replace(' ', '-')}"


def merge_manual_access_request_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_access_request_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_access_request_variances_for_group(
    items: list[PendingAccessRequestVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_manual_access_request_groups_from_variance(
    items: list[PendingAccessRequestVariance],
) -> list[ManualAccessRequestGroup]:
    out: list[ManualAccessRequestGroup] = []
    for item in items:
        derived = new_manual_access_request_group(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_manual_access_request_group(item: ManualAccessRequestGroup) -> str:
    return normalize_access_request_estimate_code(item.code)
