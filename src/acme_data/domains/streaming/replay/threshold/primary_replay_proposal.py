"""Primary replay proposals: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PrimaryReplayProposalStatus(StrEnum):
    """Where a primary replay proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryReplayProposal:
    """One primary replay proposal, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    duration_minutes: int
    model_id: str
    summary: str
    visible: bool
    expires_at: int
    status: PrimaryReplayProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryReplayProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryReplayProposalStatus) -> bool:
        match self.status:
            case PrimaryReplayProposalStatus.NEW:
                return next_ == PrimaryReplayProposalStatus.QUEUED or next_ == PrimaryReplayProposalStatus.RUNNING
            case PrimaryReplayProposalStatus.QUEUED:
                match next_:
                    case PrimaryReplayProposalStatus.DONE:
                        return True
                return False
            case PrimaryReplayProposalStatus.RUNNING:
                match next_:
                    case PrimaryReplayProposalStatus.FAILED:
                        return True
                return False
            case PrimaryReplayProposalStatus.DONE:
                match next_:
                    case PrimaryReplayProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryReplayProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary replay proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) - float(self.expires_at), 2)

    def copy(self) -> PrimaryReplayProposal:
        return PrimaryReplayProposal(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            summary=self.summary,
            visible=self.visible,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_replay_proposal(code: str, title: str) -> PrimaryReplayProposal:
    """Starts a primary replay proposal in status new."""
    return PrimaryReplayProposal(
        code=code,
        title=title,
        capacity=0,
        duration_minutes=0,
        model_id="",
        summary="",
        visible=False,
        expires_at=0,
        status=PrimaryReplayProposalStatus.NEW,
    )


class PrimaryReplayProposalRule(Protocol):
    """A rule a primary replay proposal must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryReplayProposal) -> list[str]: ...


@dataclass
class PrimaryReplayProposalRequiredCodeRule:
    message: str

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayProposalRequiredTitleRule:
    message: str

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayProposalVisibleGuardRule:
    limit: int

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        if item.visible and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryReplayProposalRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayProposalSummaryLengthRule:
    max_length: int

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryReplayProposalRequiredModelIdRule:
    message: str

    def check(self, item: PrimaryReplayProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayProposalValidator:
    """Runs every rule of a primary replay proposal."""

    rules: list[PrimaryReplayProposalRule]

    def validate(self, item: PrimaryReplayProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryReplayProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryReplayProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_replay_proposal_validator() -> PrimaryReplayProposalValidator:
    return PrimaryReplayProposalValidator(
        rules=[PrimaryReplayProposalRequiredCodeRule(message="primary replay proposal needs an entry"), PrimaryReplayProposalRequiredTitleRule(message="primary replay proposal needs this field"), PrimaryReplayProposalVisibleGuardRule(limit=16), PrimaryReplayProposalRequiredSummaryRule(message="primary replay proposal needs an entry"), PrimaryReplayProposalSummaryLengthRule(max_length=32), PrimaryReplayProposalRequiredModelIdRule(message="primary replay proposal needs a value")],
    )


class PrimaryReplayProposalStore(Protocol):
    """Keeps primary replay proposals by code."""

    def find(self, code: str) -> PrimaryReplayProposal | None: ...

    def save(self, item: PrimaryReplayProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryReplayProposal]: ...


@dataclass
class MemoryPrimaryReplayProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryReplayProposal]
    order: list[str]

    def find(self, code: str) -> PrimaryReplayProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryReplayProposal) -> None:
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

    def list(self) -> list[PrimaryReplayProposal]:
        out: list[PrimaryReplayProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_replay_proposal_store() -> PrimaryReplayProposalStore:
    return MemoryPrimaryReplayProposalStore(items={}, order=[])


@dataclass
class CachedPrimaryReplayProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryReplayProposalStore
    entries: dict[str, PrimaryReplayProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryReplayProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryReplayProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryReplayProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryReplayProposal]:
        return self.inner.list()


def new_cached_primary_replay_proposal_store(
    inner: MemoryPrimaryReplayProposalStore,
    ttl: int,
    clock: Clock,
) -> PrimaryReplayProposalStore:
    return CachedPrimaryReplayProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryReplayProposalQuery:
    """Selects primary replay proposals. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryReplayProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryReplayProposal]) -> list[PrimaryReplayProposal]:
        matched: list[PrimaryReplayProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_replay_proposals(
    store: PrimaryReplayProposalStore,
    query: PrimaryReplayProposalQuery,
) -> list[PrimaryReplayProposal]:
    return query.apply(store.list())


@dataclass
class PrimaryReplayProposalView:
    """How screens and exports show a primary replay proposal."""

    code: str
    title: str
    capacity: str
    duration_minutes_text: str
    model_id: str
    summary: str
    visible_text: str
    expires_at: str
    status_label: str


def to_primary_replay_proposal_view(item: PrimaryReplayProposal) -> PrimaryReplayProposalView:
    return PrimaryReplayProposalView(
        code=item.code,
        title=item.title,
        capacity=str(item.capacity),
        duration_minutes_text=str(item.duration_minutes),
        model_id=item.model_id,
        summary=item.summary,
        visible_text=f"{item.visible}",
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_replay_proposal_views(items: list[PrimaryReplayProposal]) -> list[PrimaryReplayProposalView]:
    views: list[PrimaryReplayProposalView] = []
    for item in items:
        views.append(to_primary_replay_proposal_view(item))
    return views


def sum_primary_replay_proposal_view(view: PrimaryReplayProposalView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_capacity) + float(parsed_duration_minutes) + float(parsed_expires_at)


def primary_replay_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_primary_replay_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
