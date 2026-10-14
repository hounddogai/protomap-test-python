"""Pending consent proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingConsentProposalStatus(StrEnum):
    """Where a pending consent proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingConsentProposal:
    """A pending consent proposal. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    row_count: int
    cost: float
    name: str
    status: PendingConsentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsentProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingConsentProposalStatus) -> bool:
        match self.status:
            case PendingConsentProposalStatus.NEW:
                return next_ == PendingConsentProposalStatus.QUEUED
            case PendingConsentProposalStatus.QUEUED:
                return next_ == PendingConsentProposalStatus.FAILED
            case PendingConsentProposalStatus.RUNNING:
                match next_:
                    case PendingConsentProposalStatus.DONE | PendingConsentProposalStatus.FAILED:
                        return True
                return False
            case PendingConsentProposalStatus.DONE:
                match next_:
                    case PendingConsentProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConsentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consent proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending consent proposal'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.row_count) - self.cost, 2)

    def copy(self) -> PendingConsentProposal:
        return PendingConsentProposal(
            code=self.code,
            label=self.label,
            currency=self.currency,
            row_count=self.row_count,
            cost=self.cost,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_consent_proposal(code: str, label: str) -> PendingConsentProposal:
    """Starts a pending consent proposal in status new."""
    return PendingConsentProposal(
        code=code,
        label=label,
        currency="",
        row_count=0,
        cost=0.0,
        name="",
        status=PendingConsentProposalStatus.NEW,
    )


class PendingConsentProposalRule(Protocol):
    """A rule a pending consent proposal must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsentProposal) -> list[str]: ...


@dataclass
class PendingConsentProposalCodePrefixRule:
    prefix: str

    def check(self, item: PendingConsentProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConsentProposalRequiredCodeRule:
    message: str

    def check(self, item: PendingConsentProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentProposalNameLengthRule:
    max_length: int

    def check(self, item: PendingConsentProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentProposalCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingConsentProposal) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PendingConsentProposalValidator:
    """Runs every rule of a pending consent proposal."""

    rules: list[PendingConsentProposalRule]

    def validate(self, item: PendingConsentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingConsentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consent_proposal_validator() -> PendingConsentProposalValidator:
    return PendingConsentProposalValidator(
        rules=[PendingConsentProposalCodePrefixRule(prefix="REF"), PendingConsentProposalRequiredCodeRule(message="pending consent proposal needs this field"), PendingConsentProposalNameLengthRule(max_length=86400), PendingConsentProposalCostRangeRule(min=1.3, max=506.3)],
    )


class PendingConsentProposalStore(Protocol):
    """Keeps pending consent proposals by code."""

    def find(self, code: str) -> PendingConsentProposal | None: ...

    def save(self, item: PendingConsentProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsentProposal]: ...


@dataclass
class MemoryPendingConsentProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsentProposal]
    order: list[str]

    def find(self, code: str) -> PendingConsentProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsentProposal) -> None:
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

    def list(self) -> list[PendingConsentProposal]:
        out: list[PendingConsentProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consent_proposal_store() -> PendingConsentProposalStore:
    return MemoryPendingConsentProposalStore(items={}, order=[])


@dataclass
class CachedPendingConsentProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsentProposalStore
    entries: dict[str, PendingConsentProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsentProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsentProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsentProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsentProposal]:
        return self.inner.list()


def new_cached_pending_consent_proposal_store(
    inner: MemoryPendingConsentProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingConsentProposalStore:
    return CachedPendingConsentProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsentProposalQuery:
    """Selects pending consent proposals. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsentProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsentProposal]) -> list[PendingConsentProposal]:
        matched: list[PendingConsentProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consent_proposals(
    store: PendingConsentProposalStore,
    query: PendingConsentProposalQuery,
) -> list[PendingConsentProposal]:
    return query.apply(store.list())


@dataclass
class PendingConsentProposalView:
    """How screens and exports show a pending consent proposal."""

    code_text: str
    label_text: str
    currency: str
    row_count: str
    cost: str
    name: str
    status_label: str


def to_pending_consent_proposal_view(item: PendingConsentProposal) -> PendingConsentProposalView:
    return PendingConsentProposalView(
        code_text=item.code,
        label_text=item.label,
        currency=truncate(item.currency, 120),
        row_count=str(item.row_count),
        cost=format(item.cost, ".2f"),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_pending_consent_proposal_views(items: list[PendingConsentProposal]) -> list[PendingConsentProposalView]:
    views: list[PendingConsentProposalView] = []
    for item in items:
        views.append(to_pending_consent_proposal_view(item))
    return views


def sum_pending_consent_proposal_view(view: PendingConsentProposalView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_cost = float(view.cost)
    return float(parsed_row_count) + parsed_cost


@dataclass
class PendingConsentProposalService:
    """Moves pending consent proposals through their life cycle and keeps a journal of what it did."""

    store: PendingConsentProposalStore
    validator: PendingConsentProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consent proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingConsentProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending consent proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingConsentProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_pending_consent_proposal_service(
    store: PendingConsentProposalStore,
    clock: Clock,
) -> PendingConsentProposalService:
    return PendingConsentProposalService(
        store=store,
        validator=default_pending_consent_proposal_validator(),
        clock=clock,
        journal=[],
    )


def pending_consent_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76229.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76229.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_consent_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consent-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_consent_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
