"""Rolling consumer lag proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingConsumerLagProposalStatus(StrEnum):
    """Where a rolling consumer lag proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingConsumerLagProposal:
    """A rolling consumer lag proposal as the consumer lag team keeps it."""

    code: str
    label: str
    priority: int
    notes: str
    contact_email: str
    score: float
    status: RollingConsumerLagProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagProposalStatus) -> bool:
        match self.status:
            case RollingConsumerLagProposalStatus.PROPOSED:
                match next_:
                    case RollingConsumerLagProposalStatus.REJECTED | RollingConsumerLagProposalStatus.WITHDRAWN:
                        return True
                return False
            case RollingConsumerLagProposalStatus.APPROVED:
                match next_:
                    case RollingConsumerLagProposalStatus.WITHDRAWN:
                        return True
                return False
            case RollingConsumerLagProposalStatus.REJECTED:
                match next_:
                    case RollingConsumerLagProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.priority) - self.score, 2)

    def copy(self) -> RollingConsumerLagProposal:
        return RollingConsumerLagProposal(
            code=self.code,
            label=self.label,
            priority=self.priority,
            notes=self.notes,
            contact_email=self.contact_email,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_consumer_lag_proposal(code: str, label: str) -> RollingConsumerLagProposal:
    """Starts a rolling consumer lag proposal in status proposed."""
    return RollingConsumerLagProposal(
        code=code,
        label=label,
        priority=0,
        notes="",
        contact_email="",
        score=0.0,
        status=RollingConsumerLagProposalStatus.PROPOSED,
    )


class RollingConsumerLagProposalRule(Protocol):
    """A rule a rolling consumer lag proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsumerLagProposal) -> list[str]: ...


@dataclass
class RollingConsumerLagProposalLabelLengthRule:
    max_length: int

    def check(self, item: RollingConsumerLagProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsumerLagProposalRequiredNotesRule:
    message: str

    def check(self, item: RollingConsumerLagProposal) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagProposalRequiredCodeRule:
    message: str

    def check(self, item: RollingConsumerLagProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagProposalPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsumerLagProposal) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class RollingConsumerLagProposalValidator:
    """Runs every rule of a rolling consumer lag proposal."""

    rules: list[RollingConsumerLagProposalRule]

    def validate(self, item: RollingConsumerLagProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingConsumerLagProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsumerLagProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consumer_lag_proposal_validator() -> RollingConsumerLagProposalValidator:
    return RollingConsumerLagProposalValidator(
        rules=[RollingConsumerLagProposalLabelLengthRule(max_length=86400), RollingConsumerLagProposalRequiredNotesRule(message="rolling consumer lag proposal needs a value"), RollingConsumerLagProposalRequiredCodeRule(message="rolling consumer lag proposal needs a value"), RollingConsumerLagProposalPriorityRangeRule(min=64, max=255)],
    )


class RollingConsumerLagProposalStore(Protocol):
    """Keeps rolling consumer lag proposals by code."""

    def find(self, code: str) -> RollingConsumerLagProposal | None: ...

    def save(self, item: RollingConsumerLagProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsumerLagProposal]: ...


@dataclass
class MemoryRollingConsumerLagProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsumerLagProposal]
    order: list[str]

    def find(self, code: str) -> RollingConsumerLagProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsumerLagProposal) -> None:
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

    def list(self) -> list[RollingConsumerLagProposal]:
        out: list[RollingConsumerLagProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consumer_lag_proposal_store() -> RollingConsumerLagProposalStore:
    return MemoryRollingConsumerLagProposalStore(items={}, order=[])


@dataclass
class CachedRollingConsumerLagProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsumerLagProposalStore
    entries: dict[str, RollingConsumerLagProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsumerLagProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsumerLagProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsumerLagProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsumerLagProposal]:
        return self.inner.list()


def new_cached_rolling_consumer_lag_proposal_store(
    inner: MemoryRollingConsumerLagProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingConsumerLagProposalStore:
    return CachedRollingConsumerLagProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsumerLagProposalQuery:
    """Selects rolling consumer lag proposals. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsumerLagProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsumerLagProposal]) -> list[RollingConsumerLagProposal]:
        matched: list[RollingConsumerLagProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consumer_lag_proposals(
    store: RollingConsumerLagProposalStore,
    query: RollingConsumerLagProposalQuery,
) -> list[RollingConsumerLagProposal]:
    return query.apply(store.list())


@dataclass
class RollingConsumerLagProposalReport:
    """Totals of rolling consumer lag proposals by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_consumer_lag_proposal_report(
    title: str,
    items: list[RollingConsumerLagProposal],
    clock: Clock,
) -> RollingConsumerLagProposalReport:
    groups: dict[str, list[RollingConsumerLagProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingConsumerLagProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return RollingConsumerLagProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingConsumerLagProposalManager:
    """Moves rolling consumer lag proposals through their life cycle and keeps a journal of what it did."""

    store: RollingConsumerLagProposalStore
    validator: RollingConsumerLagProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConsumerLagProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConsumerLagProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rolling_consumer_lag_proposal_manager(
    store: RollingConsumerLagProposalStore,
    clock: Clock,
) -> RollingConsumerLagProposalManager:
    return RollingConsumerLagProposalManager(
        store=store,
        validator=default_rolling_consumer_lag_proposal_validator(),
        clock=clock,
        journal=[],
    )


def rolling_consumer_lag_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_consumer_lag_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61260.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61260.0:
            break
        spent += amount
        accepted += 1
    return accepted
