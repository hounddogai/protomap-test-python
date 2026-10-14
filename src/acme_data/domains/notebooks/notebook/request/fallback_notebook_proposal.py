"""Fallback notebook proposals: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.audit.adaptive_snapshot_digest import (
    AdaptiveSnapshotDigest,
    adaptive_snapshot_digest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackNotebookProposalStatus(StrEnum):
    """Where a fallback notebook proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackNotebookProposal:
    """The record of a fallback notebook proposal and its current status."""

    code: str
    title: str
    ends_at: int
    floor_value: float
    category: str
    country: str
    status: FallbackNotebookProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackNotebookProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackNotebookProposalStatus) -> bool:
        match self.status:
            case FallbackNotebookProposalStatus.NEW:
                return next_ == FallbackNotebookProposalStatus.QUEUED
            case FallbackNotebookProposalStatus.QUEUED:
                return next_ == FallbackNotebookProposalStatus.RUNNING
            case FallbackNotebookProposalStatus.RUNNING:
                match next_:
                    case FallbackNotebookProposalStatus.DONE | FallbackNotebookProposalStatus.FAILED:
                        return True
                return False
            case FallbackNotebookProposalStatus.DONE:
                match next_:
                    case FallbackNotebookProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackNotebookProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback notebook proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(self.floor_value + float(self.ends_at), 2)

    def copy(self) -> FallbackNotebookProposal:
        return FallbackNotebookProposal(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            floor_value=self.floor_value,
            category=self.category,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_notebook_proposal(code: str, title: str) -> FallbackNotebookProposal:
    """Starts a fallback notebook proposal in status new."""
    return FallbackNotebookProposal(
        code=code,
        title=title,
        ends_at=0,
        floor_value=0.0,
        category="",
        country="",
        status=FallbackNotebookProposalStatus.NEW,
    )


class FallbackNotebookProposalRule(Protocol):
    """A rule a fallback notebook proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackNotebookProposal) -> list[str]: ...


@dataclass
class FallbackNotebookProposalTitleLengthRule:
    max_length: int

    def check(self, item: FallbackNotebookProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackNotebookProposalCodePrefixRule:
    prefix: str

    def check(self, item: FallbackNotebookProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackNotebookProposalRequiredCodeRule:
    message: str

    def check(self, item: FallbackNotebookProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackNotebookProposalValidator:
    """Runs every rule of a fallback notebook proposal."""

    rules: list[FallbackNotebookProposalRule]

    def validate(self, item: FallbackNotebookProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackNotebookProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackNotebookProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_notebook_proposal_validator() -> FallbackNotebookProposalValidator:
    return FallbackNotebookProposalValidator(
        rules=[FallbackNotebookProposalTitleLengthRule(max_length=80), FallbackNotebookProposalCodePrefixRule(prefix="REF"), FallbackNotebookProposalRequiredCodeRule(message="fallback notebook proposal needs this field")],
    )


class FallbackNotebookProposalStore(Protocol):
    """Keeps fallback notebook proposals by code."""

    def find(self, code: str) -> FallbackNotebookProposal | None: ...

    def save(self, item: FallbackNotebookProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackNotebookProposal]: ...


@dataclass
class MemoryFallbackNotebookProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackNotebookProposal]
    order: list[str]

    def find(self, code: str) -> FallbackNotebookProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackNotebookProposal) -> None:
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

    def list(self) -> list[FallbackNotebookProposal]:
        out: list[FallbackNotebookProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_notebook_proposal_store() -> FallbackNotebookProposalStore:
    return MemoryFallbackNotebookProposalStore(items={}, order=[])


@dataclass
class CachedFallbackNotebookProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackNotebookProposalStore
    entries: dict[str, FallbackNotebookProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackNotebookProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackNotebookProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackNotebookProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackNotebookProposal]:
        return self.inner.list()


def new_cached_fallback_notebook_proposal_store(
    inner: MemoryFallbackNotebookProposalStore,
    ttl: int,
    clock: Clock,
) -> FallbackNotebookProposalStore:
    return CachedFallbackNotebookProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackNotebookProposalQuery:
    """Selects fallback notebook proposals. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackNotebookProposal) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackNotebookProposal]) -> list[FallbackNotebookProposal]:
        matched: list[FallbackNotebookProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_notebook_proposals(
    store: FallbackNotebookProposalStore,
    query: FallbackNotebookProposalQuery,
) -> list[FallbackNotebookProposal]:
    return query.apply(store.list())


@dataclass
class FallbackNotebookProposalView:
    """How screens and exports show a fallback notebook proposal."""

    code: str
    title: str
    ends_at_text: str
    floor_value: str
    category_text: str
    country: str
    status_label: str


def to_fallback_notebook_proposal_view(item: FallbackNotebookProposal) -> FallbackNotebookProposalView:
    return FallbackNotebookProposalView(
        code=item.code,
        title=truncate(item.title, 120),
        ends_at_text=str(item.ends_at),
        floor_value=format(item.floor_value, ".2f"),
        category_text=truncate(item.category, 40),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_notebook_proposal_views(
    items: list[FallbackNotebookProposal],
) -> list[FallbackNotebookProposalView]:
    views: list[FallbackNotebookProposalView] = []
    for item in items:
        views.append(to_fallback_notebook_proposal_view(item))
    return views


def sum_fallback_notebook_proposal_view(view: FallbackNotebookProposalView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_ends_at) + parsed_floor_value


@dataclass
class FallbackNotebookProposalWorkflow:
    """Moves fallback notebook proposals through their life cycle and keeps a journal of what it did."""

    store: FallbackNotebookProposalStore
    validator: FallbackNotebookProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback notebook proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackNotebookProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback notebook proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackNotebookProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_notebook_proposal_workflow(
    store: FallbackNotebookProposalStore,
    clock: Clock,
) -> FallbackNotebookProposalWorkflow:
    return FallbackNotebookProposalWorkflow(
        store=store,
        validator=default_fallback_notebook_proposal_validator(),
        clock=clock,
        journal=[],
    )


def fallback_notebook_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_notebook_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22632.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22632.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_notebook_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_fallback_notebook_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-notebook-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_snapshot_digests_for_proposal(items: list[AdaptiveSnapshotDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_notebook_proposals_from_digest(
    items: list[AdaptiveSnapshotDigest],
) -> list[FallbackNotebookProposal]:
    out: list[FallbackNotebookProposal] = []
    for item in items:
        derived = new_fallback_notebook_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_fallback_notebook_proposal(item: FallbackNotebookProposal) -> str:
    return adaptive_snapshot_digest_bucket(item.projected_exposure())
