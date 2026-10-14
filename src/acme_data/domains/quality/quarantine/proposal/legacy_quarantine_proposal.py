"""Legacy quarantine proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyQuarantineProposalStatus(StrEnum):
    """Where a legacy quarantine proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQuarantineProposal:
    """One legacy quarantine proposal, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    sequence: int
    cost: float
    revision: int
    approved: bool
    owner_team: str
    status: LegacyQuarantineProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineProposalStatus) -> bool:
        match self.status:
            case LegacyQuarantineProposalStatus.NEW:
                return next_ == LegacyQuarantineProposalStatus.FAILED
            case LegacyQuarantineProposalStatus.QUEUED:
                return next_ == LegacyQuarantineProposalStatus.RUNNING or next_ == LegacyQuarantineProposalStatus.FAILED
            case LegacyQuarantineProposalStatus.RUNNING:
                return next_ == LegacyQuarantineProposalStatus.DONE or next_ == LegacyQuarantineProposalStatus.FAILED
            case LegacyQuarantineProposalStatus.DONE:
                return next_ == LegacyQuarantineProposalStatus.FAILED
        return False

    def move_to(self, next_: LegacyQuarantineProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'legacy quarantine proposal'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.revision) + self.cost, 2)

    def copy(self) -> LegacyQuarantineProposal:
        return LegacyQuarantineProposal(
            code=self.code,
            title=self.title,
            description=self.description,
            sequence=self.sequence,
            cost=self.cost,
            revision=self.revision,
            approved=self.approved,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_quarantine_proposal(code: str, title: str) -> LegacyQuarantineProposal:
    """Starts a legacy quarantine proposal in status new."""
    return LegacyQuarantineProposal(
        code=code,
        title=title,
        description="",
        sequence=0,
        cost=0.0,
        revision=0,
        approved=False,
        owner_team="",
        status=LegacyQuarantineProposalStatus.NEW,
    )


class LegacyQuarantineProposalRule(Protocol):
    """A rule a legacy quarantine proposal must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQuarantineProposal) -> list[str]: ...


@dataclass
class LegacyQuarantineProposalDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineProposalAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is unknown"]
        return []


@dataclass
class LegacyQuarantineProposalRequiredCodeRule:
    message: str

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQuarantineProposalRequiredDescriptionRule:
    message: str

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQuarantineProposalApprovedGuardRule:
    limit: int

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        if item.approved and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while approved"]
        return []


@dataclass
class LegacyQuarantineProposalOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineProposal) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineProposalValidator:
    """Runs every rule of a legacy quarantine proposal."""

    rules: list[LegacyQuarantineProposalRule]

    def validate(self, item: LegacyQuarantineProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQuarantineProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQuarantineProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_quarantine_proposal_validator() -> LegacyQuarantineProposalValidator:
    return LegacyQuarantineProposalValidator(
        rules=[LegacyQuarantineProposalDescriptionLengthRule(max_length=86400), LegacyQuarantineProposalAllowedDescriptionRule(allowed=["tiered"]), LegacyQuarantineProposalRequiredCodeRule(message="legacy quarantine proposal needs an entry"), LegacyQuarantineProposalRequiredDescriptionRule(message="legacy quarantine proposal needs an entry"), LegacyQuarantineProposalApprovedGuardRule(limit=80), LegacyQuarantineProposalOwnerTeamLengthRule(max_length=120)],
    )


class LegacyQuarantineProposalStore(Protocol):
    """Keeps legacy quarantine proposals by code."""

    def find(self, code: str) -> LegacyQuarantineProposal | None: ...

    def save(self, item: LegacyQuarantineProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQuarantineProposal]: ...


@dataclass
class MemoryLegacyQuarantineProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQuarantineProposal]
    order: list[str]

    def find(self, code: str) -> LegacyQuarantineProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQuarantineProposal) -> None:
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

    def list(self) -> list[LegacyQuarantineProposal]:
        out: list[LegacyQuarantineProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_quarantine_proposal_store() -> LegacyQuarantineProposalStore:
    return MemoryLegacyQuarantineProposalStore(items={}, order=[])


@dataclass
class CachedLegacyQuarantineProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQuarantineProposalStore
    entries: dict[str, LegacyQuarantineProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQuarantineProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQuarantineProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQuarantineProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQuarantineProposal]:
        return self.inner.list()


def new_cached_legacy_quarantine_proposal_store(
    inner: MemoryLegacyQuarantineProposalStore,
    ttl: int,
    clock: Clock,
) -> LegacyQuarantineProposalStore:
    return CachedLegacyQuarantineProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQuarantineProposalQuery:
    """Selects legacy quarantine proposals. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQuarantineProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQuarantineProposal]) -> list[LegacyQuarantineProposal]:
        matched: list[LegacyQuarantineProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_quarantine_proposals(
    store: LegacyQuarantineProposalStore,
    query: LegacyQuarantineProposalQuery,
) -> list[LegacyQuarantineProposal]:
    return query.apply(store.list())


@dataclass
class LegacyQuarantineProposalView:
    """How screens and exports show a legacy quarantine proposal."""

    code_text: str
    title_text: str
    description: str
    sequence: str
    cost: str
    revision: str
    approved: str
    owner_team_text: str
    status_label: str


def to_legacy_quarantine_proposal_view(item: LegacyQuarantineProposal) -> LegacyQuarantineProposalView:
    return LegacyQuarantineProposalView(
        code_text=item.code,
        title_text=item.title,
        description=item.description,
        sequence=str(item.sequence),
        cost=format(item.cost, ".2f"),
        revision=str(item.revision),
        approved=f"{item.approved}",
        owner_team_text=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_quarantine_proposal_views(
    items: list[LegacyQuarantineProposal],
) -> list[LegacyQuarantineProposalView]:
    views: list[LegacyQuarantineProposalView] = []
    for item in items:
        views.append(to_legacy_quarantine_proposal_view(item))
    return views


def sum_legacy_quarantine_proposal_view(view: LegacyQuarantineProposalView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_cost = float(view.cost)
    parsed_revision = int(view.revision)
    return float(parsed_sequence) + parsed_cost + float(parsed_revision)


@dataclass
class LegacyQuarantineProposalWorkflow:
    """Moves legacy quarantine proposals through their life cycle and keeps a journal of what it did."""

    store: LegacyQuarantineProposalStore
    validator: LegacyQuarantineProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQuarantineProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQuarantineProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_quarantine_proposal_workflow(
    store: LegacyQuarantineProposalStore,
    clock: Clock,
) -> LegacyQuarantineProposalWorkflow:
    return LegacyQuarantineProposalWorkflow(
        store=store,
        validator=default_legacy_quarantine_proposal_validator(),
        clock=clock,
        journal=[],
    )


def classify_legacy_quarantine_proposal(score: float) -> str:
    """Names the band a legacy quarantine proposal score falls in."""
    if score < 57.3:
        return "critical"
    if score < 93.0:
        return "high"
    return "minimal"


def legacy_quarantine_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_quarantine_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_legacy_quarantine_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
