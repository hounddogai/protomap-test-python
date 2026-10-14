"""Tag policy proposals: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TagPolicyProposalStatus(StrEnum):
    """Where a tag policy proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyProposal:
    """One tag policy proposal, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    starts_at: int
    revision: int
    external_ref: str
    status: TagPolicyProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyProposalStatus) -> bool:
        match self.status:
            case TagPolicyProposalStatus.PLANNED:
                match next_:
                    case TagPolicyProposalStatus.COMPLETED:
                        return True
                return False
            case TagPolicyProposalStatus.SCHEDULED:
                match next_:
                    case TagPolicyProposalStatus.IN_PROGRESS:
                        return True
                return False
            case TagPolicyProposalStatus.IN_PROGRESS:
                match next_:
                    case TagPolicyProposalStatus.COMPLETED | TagPolicyProposalStatus.CANCELLED:
                        return True
                return False
            case TagPolicyProposalStatus.COMPLETED:
                match next_:
                    case TagPolicyProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.attempts) - float(self.starts_at), 2)

    def copy(self) -> TagPolicyProposal:
        return TagPolicyProposal(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            starts_at=self.starts_at,
            revision=self.revision,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_proposal(code: str, label: str) -> TagPolicyProposal:
    """Starts a tag policy proposal in status planned."""
    return TagPolicyProposal(
        code=code,
        label=label,
        attempts=0,
        starts_at=0,
        revision=0,
        external_ref="",
        status=TagPolicyProposalStatus.PLANNED,
    )


class TagPolicyProposalStore(Protocol):
    """Keeps tag policy proposals by code."""

    def find(self, code: str) -> TagPolicyProposal | None: ...

    def save(self, item: TagPolicyProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyProposal]: ...


@dataclass
class MemoryTagPolicyProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyProposal]
    order: list[str]

    def find(self, code: str) -> TagPolicyProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyProposal) -> None:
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

    def list(self) -> list[TagPolicyProposal]:
        out: list[TagPolicyProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_proposal_store() -> TagPolicyProposalStore:
    return MemoryTagPolicyProposalStore(items={}, order=[])


@dataclass
class CachedTagPolicyProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyProposalStore
    entries: dict[str, TagPolicyProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyProposal]:
        return self.inner.list()


def new_cached_tag_policy_proposal_store(
    inner: MemoryTagPolicyProposalStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyProposalStore:
    return CachedTagPolicyProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyProposalQuery:
    """Selects tag policy proposals. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyProposal]) -> list[TagPolicyProposal]:
        matched: list[TagPolicyProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_proposals(
    store: TagPolicyProposalStore,
    query: TagPolicyProposalQuery,
) -> list[TagPolicyProposal]:
    return query.apply(store.list())


@dataclass
class TagPolicyProposalView:
    """How screens and exports show a tag policy proposal."""

    code: str
    label: str
    attempts_text: str
    starts_at: str
    revision: str
    external_ref_text: str
    status_label: str


def to_tag_policy_proposal_view(item: TagPolicyProposal) -> TagPolicyProposalView:
    return TagPolicyProposalView(
        code=item.code,
        label=item.label,
        attempts_text=str(item.attempts),
        starts_at=str(item.starts_at),
        revision=str(item.revision),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_proposal_views(items: list[TagPolicyProposal]) -> list[TagPolicyProposalView]:
    views: list[TagPolicyProposalView] = []
    for item in items:
        views.append(to_tag_policy_proposal_view(item))
    return views


def sum_tag_policy_proposal_view(view: TagPolicyProposalView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_starts_at = int(view.starts_at)
    parsed_revision = int(view.revision)
    return float(parsed_attempts) + float(parsed_starts_at) + float(parsed_revision)


def probe_tag_policy_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tag_policy_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
