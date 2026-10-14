"""Query plan proposals: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.template.fallback_measure_segment import FallbackMeasureSegment
from acme_data.domains.semantic.measure.template.lenient_measure_policy import lenient_measure_policy_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryPlanProposalStatus(StrEnum):
    """Where a query plan proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanProposal:
    """A query plan proposal. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    sequence: int
    notes: str
    capacity: int
    starts_at: int
    status: QueryPlanProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanProposalStatus) -> bool:
        match self.status:
            case QueryPlanProposalStatus.REQUESTED:
                return next_ == QueryPlanProposalStatus.GRANTED or next_ == QueryPlanProposalStatus.REVOKED
            case QueryPlanProposalStatus.GRANTED:
                return next_ == QueryPlanProposalStatus.REVOKED or next_ == QueryPlanProposalStatus.EXPIRED
            case QueryPlanProposalStatus.REVOKED:
                match next_:
                    case QueryPlanProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.sequence) + float(self.starts_at), 2)

    def copy(self) -> QueryPlanProposal:
        return QueryPlanProposal(
            code=self.code,
            name=self.name,
            channel=self.channel,
            sequence=self.sequence,
            notes=self.notes,
            capacity=self.capacity,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_proposal(code: str, name: str) -> QueryPlanProposal:
    """Starts a query plan proposal in status requested."""
    return QueryPlanProposal(
        code=code,
        name=name,
        channel="",
        sequence=0,
        notes="",
        capacity=0,
        starts_at=0,
        status=QueryPlanProposalStatus.REQUESTED,
    )


class QueryPlanProposalRule(Protocol):
    """A rule a query plan proposal must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanProposal) -> list[str]: ...


@dataclass
class QueryPlanProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanProposal) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanProposal) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanProposalRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanProposalChannelLengthRule:
    max_length: int

    def check(self, item: QueryPlanProposal) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanProposalCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanProposalValidator:
    """Runs every rule of a query plan proposal."""

    rules: list[QueryPlanProposalRule]

    def validate(self, item: QueryPlanProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_proposal_validator() -> QueryPlanProposalValidator:
    return QueryPlanProposalValidator(
        rules=[QueryPlanProposalSequenceRangeRule(min=16, max=80), QueryPlanProposalCapacityRangeRule(min=80, max=255), QueryPlanProposalRequiredCodeRule(message="query plan proposal needs an entry"), QueryPlanProposalChannelLengthRule(max_length=64), QueryPlanProposalCodePrefixRule(prefix="X")],
    )


class QueryPlanProposalStore(Protocol):
    """Keeps query plan proposals by code."""

    def find(self, code: str) -> QueryPlanProposal | None: ...

    def save(self, item: QueryPlanProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanProposal]: ...


@dataclass
class MemoryQueryPlanProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanProposal]
    order: list[str]

    def find(self, code: str) -> QueryPlanProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanProposal) -> None:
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

    def list(self) -> list[QueryPlanProposal]:
        out: list[QueryPlanProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_proposal_store() -> QueryPlanProposalStore:
    return MemoryQueryPlanProposalStore(items={}, order=[])


@dataclass
class CachedQueryPlanProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanProposalStore
    entries: dict[str, QueryPlanProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanProposal]:
        return self.inner.list()


def new_cached_query_plan_proposal_store(
    inner: MemoryQueryPlanProposalStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanProposalStore:
    return CachedQueryPlanProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanProposalQuery:
    """Selects query plan proposals. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanProposal]) -> list[QueryPlanProposal]:
        matched: list[QueryPlanProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_proposals(
    store: QueryPlanProposalStore,
    query: QueryPlanProposalQuery,
) -> list[QueryPlanProposal]:
    return query.apply(store.list())


@dataclass
class QueryPlanProposalView:
    """How screens and exports show a query plan proposal."""

    code: str
    name: str
    channel: str
    sequence: str
    notes_text: str
    capacity: str
    starts_at_text: str
    status_label: str


def to_query_plan_proposal_view(item: QueryPlanProposal) -> QueryPlanProposalView:
    return QueryPlanProposalView(
        code=item.code,
        name=item.name,
        channel=item.channel,
        sequence=str(item.sequence),
        notes_text=item.notes,
        capacity=str(item.capacity),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_proposal_views(items: list[QueryPlanProposal]) -> list[QueryPlanProposalView]:
    views: list[QueryPlanProposalView] = []
    for item in items:
        views.append(to_query_plan_proposal_view(item))
    return views


def sum_query_plan_proposal_view(view: QueryPlanProposalView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_capacity = int(view.capacity)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_sequence) + float(parsed_capacity) + float(parsed_starts_at)


@dataclass
class QueryPlanProposalWorkflow:
    """Moves query plan proposals through their life cycle and keeps a journal of what it did."""

    store: QueryPlanProposalStore
    validator: QueryPlanProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_query_plan_proposal_workflow(store: QueryPlanProposalStore, clock: Clock) -> QueryPlanProposalWorkflow:
    return QueryPlanProposalWorkflow(
        store=store,
        validator=default_query_plan_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_query_plan_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_query_plan_proposal_code(code: str) -> str:
    """Puts a query plan proposal code in its canonical QPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPP-"):
        return clean
    return f"QPP-{clean.replace(' ', '-')}"


def summarize_fallback_measure_segments_for_proposal(items: list[FallbackMeasureSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_query_plan_proposals_from_segment(items: list[FallbackMeasureSegment]) -> list[QueryPlanProposal]:
    out: list[QueryPlanProposal] = []
    for item in items:
        derived = new_query_plan_proposal(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_query_plan_proposal(item: QueryPlanProposal) -> float:
    return lenient_measure_policy_weight(7, True)
