"""Rolling dead letter proposals: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.rollup.legacy_partition_plan_policy import LegacyPartitionPlanPolicy
from acme_data.domains.streaming.partition_plan.rollup.manual_partition_plan_override import (
    normalize_manual_partition_plan_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeadLetterProposalStatus(StrEnum):
    """Where a rolling dead letter proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingDeadLetterProposal:
    """One rolling dead letter proposal, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    accuracy: float
    null_ratio: float
    budget: float
    amount: float
    title: str
    timezone: str
    status: RollingDeadLetterProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeadLetterProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingDeadLetterProposalStatus) -> bool:
        match self.status:
            case RollingDeadLetterProposalStatus.PROPOSED:
                match next_:
                    case RollingDeadLetterProposalStatus.REJECTED:
                        return True
                return False
            case RollingDeadLetterProposalStatus.APPROVED:
                match next_:
                    case RollingDeadLetterProposalStatus.REJECTED | RollingDeadLetterProposalStatus.WITHDRAWN:
                        return True
                return False
            case RollingDeadLetterProposalStatus.REJECTED:
                return next_ == RollingDeadLetterProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingDeadLetterProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dead letter proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling dead letter proposal'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.accuracy + self.budget, 2)

    def copy(self) -> RollingDeadLetterProposal:
        return RollingDeadLetterProposal(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            accuracy=self.accuracy,
            null_ratio=self.null_ratio,
            budget=self.budget,
            amount=self.amount,
            title=self.title,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_dead_letter_proposal(code: str, name: str) -> RollingDeadLetterProposal:
    """Starts a rolling dead letter proposal in status proposed."""
    return RollingDeadLetterProposal(
        code=code,
        name=name,
        pinned=False,
        accuracy=0.0,
        null_ratio=0.0,
        budget=0.0,
        amount=0.0,
        title="",
        timezone="",
        status=RollingDeadLetterProposalStatus.PROPOSED,
    )


class RollingDeadLetterProposalRule(Protocol):
    """A rule a rolling dead letter proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeadLetterProposal) -> list[str]: ...


@dataclass
class RollingDeadLetterProposalRequiredCodeRule:
    message: str

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeadLetterProposalAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class RollingDeadLetterProposalNameLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterProposalCodePrefixRule:
    prefix: str

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingDeadLetterProposalTitleLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterProposalRequiredTitleRule:
    message: str

    def check(self, item: RollingDeadLetterProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDeadLetterProposalValidator:
    """Runs every rule of a rolling dead letter proposal."""

    rules: list[RollingDeadLetterProposalRule]

    def validate(self, item: RollingDeadLetterProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDeadLetterProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeadLetterProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dead_letter_proposal_validator() -> RollingDeadLetterProposalValidator:
    return RollingDeadLetterProposalValidator(
        rules=[RollingDeadLetterProposalRequiredCodeRule(message="rolling dead letter proposal needs this field"), RollingDeadLetterProposalAllowedTitleRule(allowed=["manual", "batched", "legacy"]), RollingDeadLetterProposalNameLengthRule(max_length=120), RollingDeadLetterProposalCodePrefixRule(prefix="ACM"), RollingDeadLetterProposalTitleLengthRule(max_length=16), RollingDeadLetterProposalRequiredTitleRule(message="rolling dead letter proposal needs a value")],
    )


class RollingDeadLetterProposalStore(Protocol):
    """Keeps rolling dead letter proposals by code."""

    def find(self, code: str) -> RollingDeadLetterProposal | None: ...

    def save(self, item: RollingDeadLetterProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeadLetterProposal]: ...


@dataclass
class MemoryRollingDeadLetterProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeadLetterProposal]
    order: list[str]

    def find(self, code: str) -> RollingDeadLetterProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeadLetterProposal) -> None:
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

    def list(self) -> list[RollingDeadLetterProposal]:
        out: list[RollingDeadLetterProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dead_letter_proposal_store() -> RollingDeadLetterProposalStore:
    return MemoryRollingDeadLetterProposalStore(items={}, order=[])


@dataclass
class CachedRollingDeadLetterProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeadLetterProposalStore
    entries: dict[str, RollingDeadLetterProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeadLetterProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeadLetterProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeadLetterProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeadLetterProposal]:
        return self.inner.list()


def new_cached_rolling_dead_letter_proposal_store(
    inner: MemoryRollingDeadLetterProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingDeadLetterProposalStore:
    return CachedRollingDeadLetterProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeadLetterProposalQuery:
    """Selects rolling dead letter proposals. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeadLetterProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeadLetterProposal]) -> list[RollingDeadLetterProposal]:
        matched: list[RollingDeadLetterProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dead_letter_proposals(
    store: RollingDeadLetterProposalStore,
    query: RollingDeadLetterProposalQuery,
) -> list[RollingDeadLetterProposal]:
    return query.apply(store.list())


@dataclass
class RollingDeadLetterProposalReport:
    """Totals of rolling dead letter proposals by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_dead_letter_proposal_report(
    title: str,
    items: list[RollingDeadLetterProposal],
    clock: Clock,
) -> RollingDeadLetterProposalReport:
    groups: dict[str, list[RollingDeadLetterProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeadLetterProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return RollingDeadLetterProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingDeadLetterProposalDesk:
    """Moves rolling dead letter proposals through their life cycle and keeps a journal of what it did."""

    store: RollingDeadLetterProposalStore
    validator: RollingDeadLetterProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDeadLetterProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDeadLetterProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rolling_dead_letter_proposal_desk(
    store: RollingDeadLetterProposalStore,
    clock: Clock,
) -> RollingDeadLetterProposalDesk:
    return RollingDeadLetterProposalDesk(
        store=store,
        validator=default_rolling_dead_letter_proposal_validator(),
        clock=clock,
        journal=[],
    )


def probe_rolling_dead_letter_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-dead-letter-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_dead_letter_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34416.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34416.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_dead_letter_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_partition_plan_policies_for_proposal(
    items: list[LegacyPartitionPlanPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_rolling_dead_letter_proposals_from_policy(
    items: list[LegacyPartitionPlanPolicy],
) -> list[RollingDeadLetterProposal]:
    out: list[RollingDeadLetterProposal] = []
    for item in items:
        derived = new_rolling_dead_letter_proposal(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_rolling_dead_letter_proposal(item: RollingDeadLetterProposal) -> str:
    return normalize_manual_partition_plan_override_code(item.code)
