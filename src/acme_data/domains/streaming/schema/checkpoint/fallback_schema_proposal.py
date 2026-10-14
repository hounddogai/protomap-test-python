"""Fallback schema proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackSchemaProposalStatus(StrEnum):
    """Where a fallback schema proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackSchemaProposal:
    """One fallback schema proposal, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    null_ratio: float
    archived: bool
    pinned: bool
    channel: str
    segment: str
    status: FallbackSchemaProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackSchemaProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackSchemaProposalStatus) -> bool:
        match self.status:
            case FallbackSchemaProposalStatus.IDLE:
                return next_ == FallbackSchemaProposalStatus.READY
            case FallbackSchemaProposalStatus.WARMING:
                return next_ == FallbackSchemaProposalStatus.READY or next_ == FallbackSchemaProposalStatus.STOPPED
            case FallbackSchemaProposalStatus.READY:
                match next_:
                    case FallbackSchemaProposalStatus.DRAINING | FallbackSchemaProposalStatus.STOPPED:
                        return True
                return False
            case FallbackSchemaProposalStatus.DRAINING:
                return next_ == FallbackSchemaProposalStatus.STOPPED
        return False

    def move_to(self, next_: FallbackSchemaProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schema proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback schema proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> FallbackSchemaProposal:
        return FallbackSchemaProposal(
            code=self.code,
            label=self.label,
            description=self.description,
            null_ratio=self.null_ratio,
            archived=self.archived,
            pinned=self.pinned,
            channel=self.channel,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_schema_proposal(code: str, label: str) -> FallbackSchemaProposal:
    """Starts a fallback schema proposal in status idle."""
    return FallbackSchemaProposal(
        code=code,
        label=label,
        description="",
        null_ratio=0.0,
        archived=False,
        pinned=False,
        channel="",
        segment="",
        status=FallbackSchemaProposalStatus.IDLE,
    )


class FallbackSchemaProposalRule(Protocol):
    """A rule a fallback schema proposal must pass. Check returns its problems, or none."""

    def check(self, item: FallbackSchemaProposal) -> list[str]: ...


@dataclass
class FallbackSchemaProposalCodePrefixRule:
    prefix: str

    def check(self, item: FallbackSchemaProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackSchemaProposalLabelLengthRule:
    max_length: int

    def check(self, item: FallbackSchemaProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackSchemaProposalAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackSchemaProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class FallbackSchemaProposalValidator:
    """Runs every rule of a fallback schema proposal."""

    rules: list[FallbackSchemaProposalRule]

    def validate(self, item: FallbackSchemaProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackSchemaProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackSchemaProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schema_proposal_validator() -> FallbackSchemaProposalValidator:
    return FallbackSchemaProposalValidator(
        rules=[FallbackSchemaProposalCodePrefixRule(prefix="OPS"), FallbackSchemaProposalLabelLengthRule(max_length=64), FallbackSchemaProposalAllowedLabelRule(allowed=["global", "batched", "pending"])],
    )


class FallbackSchemaProposalStore(Protocol):
    """Keeps fallback schema proposals by code."""

    def find(self, code: str) -> FallbackSchemaProposal | None: ...

    def save(self, item: FallbackSchemaProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackSchemaProposal]: ...


@dataclass
class MemoryFallbackSchemaProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackSchemaProposal]
    order: list[str]

    def find(self, code: str) -> FallbackSchemaProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackSchemaProposal) -> None:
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

    def list(self) -> list[FallbackSchemaProposal]:
        out: list[FallbackSchemaProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schema_proposal_store() -> FallbackSchemaProposalStore:
    return MemoryFallbackSchemaProposalStore(items={}, order=[])


@dataclass
class CachedFallbackSchemaProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackSchemaProposalStore
    entries: dict[str, FallbackSchemaProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackSchemaProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackSchemaProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackSchemaProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackSchemaProposal]:
        return self.inner.list()


def new_cached_fallback_schema_proposal_store(
    inner: MemoryFallbackSchemaProposalStore,
    ttl: int,
    clock: Clock,
) -> FallbackSchemaProposalStore:
    return CachedFallbackSchemaProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackSchemaProposalQuery:
    """Selects fallback schema proposals. Empty fields match all."""

    channel: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackSchemaProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackSchemaProposal]) -> list[FallbackSchemaProposal]:
        matched: list[FallbackSchemaProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schema_proposals(
    store: FallbackSchemaProposalStore,
    query: FallbackSchemaProposalQuery,
) -> list[FallbackSchemaProposal]:
    return query.apply(store.list())


@dataclass
class FallbackSchemaProposalView:
    """How screens and exports show a fallback schema proposal."""

    code: str
    label: str
    description: str
    null_ratio: str
    archived: str
    pinned: str
    channel: str
    segment: str
    status_label: str


def to_fallback_schema_proposal_view(item: FallbackSchemaProposal) -> FallbackSchemaProposalView:
    return FallbackSchemaProposalView(
        code=item.code,
        label=item.label,
        description=item.description,
        null_ratio=format(item.null_ratio, ".2f"),
        archived=f"{item.archived}",
        pinned=f"{item.pinned}",
        channel=item.channel,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schema_proposal_views(items: list[FallbackSchemaProposal]) -> list[FallbackSchemaProposalView]:
    views: list[FallbackSchemaProposalView] = []
    for item in items:
        views.append(to_fallback_schema_proposal_view(item))
    return views


def sum_fallback_schema_proposal_view(view: FallbackSchemaProposalView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


@dataclass
class FallbackSchemaProposalWorkflow:
    """Moves fallback schema proposals through their life cycle and keeps a journal of what it did."""

    store: FallbackSchemaProposalStore
    validator: FallbackSchemaProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackSchemaProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schema proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackSchemaProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_fallback_schema_proposal_workflow(
    store: FallbackSchemaProposalStore,
    clock: Clock,
) -> FallbackSchemaProposalWorkflow:
    return FallbackSchemaProposalWorkflow(
        store=store,
        validator=default_fallback_schema_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_schema_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-schema-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_schema_proposal(score: float) -> str:
    """Names the band a fallback schema proposal score falls in."""
    if score < 65.5:
        return "low"
    if score < 71.8:
        return "elevated"
    if score < 96.7:
        return "ok"
    return "high"
