"""Pending throttle proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingThrottleProposalStatus(StrEnum):
    """Where a pending throttle proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingThrottleProposal:
    """One pending throttle proposal, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    archived: bool
    partition: str
    visible: bool
    starts_at: int
    threshold: float
    version: int
    notes: str
    reviewer: str
    status: PendingThrottleProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingThrottleProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingThrottleProposalStatus) -> bool:
        match self.status:
            case PendingThrottleProposalStatus.PROPOSED:
                match next_:
                    case PendingThrottleProposalStatus.APPROVED | PendingThrottleProposalStatus.WITHDRAWN:
                        return True
                return False
            case PendingThrottleProposalStatus.APPROVED:
                return next_ == PendingThrottleProposalStatus.WITHDRAWN
            case PendingThrottleProposalStatus.REJECTED:
                return next_ == PendingThrottleProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingThrottleProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending throttle proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) - float(self.version), 2)

    def copy(self) -> PendingThrottleProposal:
        return PendingThrottleProposal(
            code=self.code,
            name=self.name,
            description=self.description,
            archived=self.archived,
            partition=self.partition,
            visible=self.visible,
            starts_at=self.starts_at,
            threshold=self.threshold,
            version=self.version,
            notes=self.notes,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_throttle_proposal(code: str, name: str) -> PendingThrottleProposal:
    """Starts a pending throttle proposal in status proposed."""
    return PendingThrottleProposal(
        code=code,
        name=name,
        description="",
        archived=False,
        partition="",
        visible=False,
        starts_at=0,
        threshold=0.0,
        version=0,
        notes="",
        reviewer="",
        status=PendingThrottleProposalStatus.PROPOSED,
    )


class PendingThrottleProposalRule(Protocol):
    """A rule a pending throttle proposal must pass. Check returns its problems, or none."""

    def check(self, item: PendingThrottleProposal) -> list[str]: ...


@dataclass
class PendingThrottleProposalArchivedGuardRule:
    limit: int

    def check(self, item: PendingThrottleProposal) -> list[str]:
        if item.archived and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingThrottleProposalPartitionLengthRule:
    max_length: int

    def check(self, item: PendingThrottleProposal) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingThrottleProposalCodeLengthRule:
    max_length: int

    def check(self, item: PendingThrottleProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingThrottleProposalThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingThrottleProposal) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingThrottleProposalRequiredPartitionRule:
    message: str

    def check(self, item: PendingThrottleProposal) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingThrottleProposalValidator:
    """Runs every rule of a pending throttle proposal."""

    rules: list[PendingThrottleProposalRule]

    def validate(self, item: PendingThrottleProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingThrottleProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingThrottleProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_throttle_proposal_validator() -> PendingThrottleProposalValidator:
    return PendingThrottleProposalValidator(
        rules=[PendingThrottleProposalArchivedGuardRule(limit=3600), PendingThrottleProposalPartitionLengthRule(max_length=16), PendingThrottleProposalCodeLengthRule(max_length=255), PendingThrottleProposalThresholdRangeRule(min=2.8, max=2435.9), PendingThrottleProposalRequiredPartitionRule(message="pending throttle proposal needs a value")],
    )


class PendingThrottleProposalStore(Protocol):
    """Keeps pending throttle proposals by code."""

    def find(self, code: str) -> PendingThrottleProposal | None: ...

    def save(self, item: PendingThrottleProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingThrottleProposal]: ...


@dataclass
class MemoryPendingThrottleProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingThrottleProposal]
    order: list[str]

    def find(self, code: str) -> PendingThrottleProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingThrottleProposal) -> None:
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

    def list(self) -> list[PendingThrottleProposal]:
        out: list[PendingThrottleProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_throttle_proposal_store() -> PendingThrottleProposalStore:
    return MemoryPendingThrottleProposalStore(items={}, order=[])


@dataclass
class CachedPendingThrottleProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingThrottleProposalStore
    entries: dict[str, PendingThrottleProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingThrottleProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingThrottleProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingThrottleProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingThrottleProposal]:
        return self.inner.list()


def new_cached_pending_throttle_proposal_store(
    inner: MemoryPendingThrottleProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingThrottleProposalStore:
    return CachedPendingThrottleProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingThrottleProposalQuery:
    """Selects pending throttle proposals. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingThrottleProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingThrottleProposal]) -> list[PendingThrottleProposal]:
        matched: list[PendingThrottleProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_throttle_proposals(
    store: PendingThrottleProposalStore,
    query: PendingThrottleProposalQuery,
) -> list[PendingThrottleProposal]:
    return query.apply(store.list())


@dataclass
class PendingThrottleProposalView:
    """How screens and exports show a pending throttle proposal."""

    code: str
    name: str
    description_text: str
    archived_text: str
    partition: str
    visible: str
    starts_at: str
    threshold_text: str
    version: str
    notes: str
    reviewer: str
    status_label: str


def to_pending_throttle_proposal_view(item: PendingThrottleProposal) -> PendingThrottleProposalView:
    return PendingThrottleProposalView(
        code=item.code,
        name=item.name,
        description_text=item.description,
        archived_text=f"{item.archived}",
        partition=item.partition,
        visible=f"{item.visible}",
        starts_at=str(item.starts_at),
        threshold_text=format(item.threshold, ".2f"),
        version=str(item.version),
        notes=item.notes,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_pending_throttle_proposal_views(items: list[PendingThrottleProposal]) -> list[PendingThrottleProposalView]:
    views: list[PendingThrottleProposalView] = []
    for item in items:
        views.append(to_pending_throttle_proposal_view(item))
    return views


def sum_pending_throttle_proposal_view(view: PendingThrottleProposalView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_threshold = float(view.threshold_text)
    parsed_version = int(view.version)
    return float(parsed_starts_at) + parsed_threshold + float(parsed_version)


@dataclass
class PendingThrottleProposalDesk:
    """Moves pending throttle proposals through their life cycle and keeps a journal of what it did."""

    store: PendingThrottleProposalStore
    validator: PendingThrottleProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending throttle proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingThrottleProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending throttle proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingThrottleProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_throttle_proposal_desk(
    store: PendingThrottleProposalStore,
    clock: Clock,
) -> PendingThrottleProposalDesk:
    return PendingThrottleProposalDesk(
        store=store,
        validator=default_pending_throttle_proposal_validator(),
        clock=clock,
        journal=[],
    )


def pending_throttle_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def pending_throttle_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
