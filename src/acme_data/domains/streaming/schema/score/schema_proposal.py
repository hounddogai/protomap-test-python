"""Schema proposals: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_profile import (
    ConsumerLagProfile,
    classify_consumer_lag_profile,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchemaProposalStatus(StrEnum):
    """Where a schema proposal is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaProposal:
    """The record of a schema proposal and its current status."""

    code: str
    title: str
    attempts: int
    model_id: str
    batch_size: int
    checksum: str
    tags: list[str]
    freshness_hours: int
    archived: bool
    external_ref: str
    status: SchemaProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaProposalStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaProposalStatus) -> bool:
        match self.status:
            case SchemaProposalStatus.CREATED:
                return next_ == SchemaProposalStatus.PUBLISHED or next_ == SchemaProposalStatus.RETIRED
            case SchemaProposalStatus.VALIDATED:
                return next_ == SchemaProposalStatus.PUBLISHED
            case SchemaProposalStatus.PUBLISHED:
                match next_:
                    case SchemaProposalStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) * float(self.freshness_hours), 2)

    def copy(self) -> SchemaProposal:
        return SchemaProposal(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            model_id=self.model_id,
            batch_size=self.batch_size,
            checksum=self.checksum,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_proposal(code: str, title: str) -> SchemaProposal:
    """Starts a schema proposal in status created."""
    return SchemaProposal(
        code=code,
        title=title,
        attempts=0,
        model_id="",
        batch_size=0,
        checksum="",
        tags=[],
        freshness_hours=0,
        archived=False,
        external_ref="",
        status=SchemaProposalStatus.CREATED,
    )


class SchemaProposalRule(Protocol):
    """A rule a schema proposal must pass. Check returns its problems, or none."""

    def check(self, item: SchemaProposal) -> list[str]: ...


@dataclass
class SchemaProposalRequiredTitleRule:
    message: str

    def check(self, item: SchemaProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaProposalRequiredChecksumRule:
    message: str

    def check(self, item: SchemaProposal) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaProposalChecksumLengthRule:
    max_length: int

    def check(self, item: SchemaProposal) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaProposalAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: SchemaProposal) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class SchemaProposalModelIdLengthRule:
    max_length: int

    def check(self, item: SchemaProposal) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaProposalValidator:
    """Runs every rule of a schema proposal."""

    rules: list[SchemaProposalRule]

    def validate(self, item: SchemaProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_proposal_validator() -> SchemaProposalValidator:
    return SchemaProposalValidator(
        rules=[SchemaProposalRequiredTitleRule(message="schema proposal needs this field"), SchemaProposalRequiredChecksumRule(message="schema proposal needs an entry"), SchemaProposalChecksumLengthRule(max_length=255), SchemaProposalAttemptsRangeRule(min=32, max=3600), SchemaProposalModelIdLengthRule(max_length=86400)],
    )


class SchemaProposalStore(Protocol):
    """Keeps schema proposals by code."""

    def find(self, code: str) -> SchemaProposal | None: ...

    def save(self, item: SchemaProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaProposal]: ...


@dataclass
class MemorySchemaProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaProposal]
    order: list[str]

    def find(self, code: str) -> SchemaProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaProposal) -> None:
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

    def list(self) -> list[SchemaProposal]:
        out: list[SchemaProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_proposal_store() -> SchemaProposalStore:
    return MemorySchemaProposalStore(items={}, order=[])


@dataclass
class CachedSchemaProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaProposalStore
    entries: dict[str, SchemaProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaProposal]:
        return self.inner.list()


def new_cached_schema_proposal_store(
    inner: MemorySchemaProposalStore,
    ttl: int,
    clock: Clock,
) -> SchemaProposalStore:
    return CachedSchemaProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaProposalQuery:
    """Selects schema proposals. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaProposal]) -> list[SchemaProposal]:
        matched: list[SchemaProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_proposals(store: SchemaProposalStore, query: SchemaProposalQuery) -> list[SchemaProposal]:
    return query.apply(store.list())


@dataclass
class SchemaProposalView:
    """How screens and exports show a schema proposal."""

    code: str
    title: str
    attempts_text: str
    model_id: str
    batch_size: str
    checksum_text: str
    freshness_hours_text: str
    archived_text: str
    external_ref_text: str
    status_label: str


def to_schema_proposal_view(item: SchemaProposal) -> SchemaProposalView:
    return SchemaProposalView(
        code=item.code,
        title=item.title,
        attempts_text=str(item.attempts),
        model_id=item.model_id,
        batch_size=str(item.batch_size),
        checksum_text=item.checksum,
        freshness_hours_text=str(item.freshness_hours),
        archived_text=f"{item.archived}",
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_schema_proposal_views(items: list[SchemaProposal]) -> list[SchemaProposalView]:
    views: list[SchemaProposalView] = []
    for item in items:
        views.append(to_schema_proposal_view(item))
    return views


def sum_schema_proposal_view(view: SchemaProposalView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_attempts) + float(parsed_batch_size) + float(parsed_freshness_hours)


def probe_schema_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def schema_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86390.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86390.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_consumer_lag_profiles_for_proposal(items: list[ConsumerLagProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_schema_proposals_from_profile(items: list[ConsumerLagProfile]) -> list[SchemaProposal]:
    out: list[SchemaProposal] = []
    for item in items:
        derived = new_schema_proposal(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_schema_proposal(item: SchemaProposal) -> str:
    return classify_consumer_lag_profile(item.weighted_volume())
