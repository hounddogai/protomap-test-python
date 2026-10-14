"""Schedule proposals: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.review.batched_snapshot_reservation import (
    batched_snapshot_reservation_weight,
)
from acme_data.domains.notebooks.snapshot.review.tiered_snapshot_review import TieredSnapshotReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduleProposalStatus(StrEnum):
    """Where a schedule proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleProposal:
    """A schedule proposal. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    ceiling: float
    visible: bool
    status: ScheduleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleProposalStatus) -> bool:
        match self.status:
            case ScheduleProposalStatus.OPEN:
                return next_ == ScheduleProposalStatus.IN_REVIEW
            case ScheduleProposalStatus.IN_REVIEW:
                match next_:
                    case ScheduleProposalStatus.RESOLVED | ScheduleProposalStatus.REOPENED:
                        return True
                return False
            case ScheduleProposalStatus.RESOLVED:
                return next_ == ScheduleProposalStatus.REOPENED or next_ == ScheduleProposalStatus.ARCHIVED
            case ScheduleProposalStatus.REOPENED:
                return next_ == ScheduleProposalStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_volume(self) -> float:
        return round(self.ceiling + float(self.duration_minutes), 2)

    def copy(self) -> ScheduleProposal:
        return ScheduleProposal(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_proposal(code: str, label: str) -> ScheduleProposal:
    """Starts a schedule proposal in status open."""
    return ScheduleProposal(
        code=code,
        label=label,
        duration_minutes=0,
        ceiling=0.0,
        visible=False,
        status=ScheduleProposalStatus.OPEN,
    )


class ScheduleProposalRule(Protocol):
    """A rule a schedule proposal must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleProposal) -> list[str]: ...


@dataclass
class ScheduleProposalCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduleProposal) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleProposalVisibleGuardRule:
    limit: int

    def check(self, item: ScheduleProposal) -> list[str]:
        if item.visible and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduleProposalLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleProposalRequiredLabelRule:
    message: str

    def check(self, item: ScheduleProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduleProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class ScheduleProposalValidator:
    """Runs every rule of a schedule proposal."""

    rules: list[ScheduleProposalRule]

    def validate(self, item: ScheduleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_proposal_validator() -> ScheduleProposalValidator:
    return ScheduleProposalValidator(
        rules=[ScheduleProposalCeilingRangeRule(min=8.8, max=4343.1), ScheduleProposalVisibleGuardRule(limit=80), ScheduleProposalLabelLengthRule(max_length=1000), ScheduleProposalRequiredLabelRule(message="schedule proposal needs a value"), ScheduleProposalAllowedLabelRule(allowed=["global"])],
    )


class ScheduleProposalStore(Protocol):
    """Keeps schedule proposals by code."""

    def find(self, code: str) -> ScheduleProposal | None: ...

    def save(self, item: ScheduleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleProposal]: ...


@dataclass
class MemoryScheduleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleProposal]
    order: list[str]

    def find(self, code: str) -> ScheduleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleProposal) -> None:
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

    def list(self) -> list[ScheduleProposal]:
        out: list[ScheduleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_proposal_store() -> ScheduleProposalStore:
    return MemoryScheduleProposalStore(items={}, order=[])


@dataclass
class CachedScheduleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleProposalStore
    entries: dict[str, ScheduleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleProposal]:
        return self.inner.list()


def new_cached_schedule_proposal_store(
    inner: MemoryScheduleProposalStore,
    ttl: int,
    clock: Clock,
) -> ScheduleProposalStore:
    return CachedScheduleProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleProposalQuery:
    """Selects schedule proposals. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleProposal]) -> list[ScheduleProposal]:
        matched: list[ScheduleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_proposals(store: ScheduleProposalStore, query: ScheduleProposalQuery) -> list[ScheduleProposal]:
    return query.apply(store.list())


@dataclass
class ScheduleProposalView:
    """How screens and exports show a schedule proposal."""

    code: str
    label: str
    duration_minutes: str
    ceiling_text: str
    visible: str
    status_label: str


def to_schedule_proposal_view(item: ScheduleProposal) -> ScheduleProposalView:
    return ScheduleProposalView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        ceiling_text=format(item.ceiling, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_schedule_proposal_views(items: list[ScheduleProposal]) -> list[ScheduleProposalView]:
    views: list[ScheduleProposalView] = []
    for item in items:
        views.append(to_schedule_proposal_view(item))
    return views


def sum_schedule_proposal_view(view: ScheduleProposalView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_duration_minutes) + parsed_ceiling


@dataclass
class ScheduleProposalManager:
    """Moves schedule proposals through their life cycle and keeps a journal of what it did."""

    store: ScheduleProposalStore
    validator: ScheduleProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_schedule_proposal_manager(store: ScheduleProposalStore, clock: Clock) -> ScheduleProposalManager:
    return ScheduleProposalManager(
        store=store,
        validator=default_schedule_proposal_validator(),
        clock=clock,
        journal=[],
    )


def merge_schedule_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schedule_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_schedule_proposal_code(code: str) -> str:
    """Puts a schedule proposal code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def schedule_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10320.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10320.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_tiered_snapshot_reviews_for_proposal(items: list[TieredSnapshotReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_schedule_proposals_from_review(items: list[TieredSnapshotReview]) -> list[ScheduleProposal]:
    out: list[ScheduleProposal] = []
    for item in items:
        derived = new_schedule_proposal(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_schedule_proposal(item: ScheduleProposal) -> float:
    return batched_snapshot_reservation_weight(4, True)
