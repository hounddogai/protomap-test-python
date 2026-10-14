"""Rolling feature view proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingFeatureViewProposalStatus(StrEnum):
    """Where a rolling feature view proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingFeatureViewProposal:
    """The record of a rolling feature view proposal and its current status."""

    code: str
    label: str
    phone: str
    channel: str
    null_ratio: float
    description: str
    threshold: float
    ceiling: float
    updated_at: int
    owner_id: str
    freshness_hours: int
    status: RollingFeatureViewProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingFeatureViewProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingFeatureViewProposalStatus) -> bool:
        match self.status:
            case RollingFeatureViewProposalStatus.OPEN:
                return next_ == RollingFeatureViewProposalStatus.IN_REVIEW or next_ == RollingFeatureViewProposalStatus.REOPENED
            case RollingFeatureViewProposalStatus.IN_REVIEW:
                match next_:
                    case RollingFeatureViewProposalStatus.REOPENED | RollingFeatureViewProposalStatus.ARCHIVED:
                        return True
                return False
            case RollingFeatureViewProposalStatus.RESOLVED:
                match next_:
                    case RollingFeatureViewProposalStatus.ARCHIVED:
                        return True
                return False
            case RollingFeatureViewProposalStatus.REOPENED:
                match next_:
                    case RollingFeatureViewProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingFeatureViewProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling feature view proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling feature view proposal'} {self.code}"

    def effective_total(self) -> float:
        return round(self.null_ratio + float(self.freshness_hours), 2)

    def copy(self) -> RollingFeatureViewProposal:
        return RollingFeatureViewProposal(
            code=self.code,
            label=self.label,
            phone=self.phone,
            channel=self.channel,
            null_ratio=self.null_ratio,
            description=self.description,
            threshold=self.threshold,
            ceiling=self.ceiling,
            updated_at=self.updated_at,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_feature_view_proposal(code: str, label: str) -> RollingFeatureViewProposal:
    """Starts a rolling feature view proposal in status open."""
    return RollingFeatureViewProposal(
        code=code,
        label=label,
        phone="",
        channel="",
        null_ratio=0.0,
        description="",
        threshold=0.0,
        ceiling=0.0,
        updated_at=0,
        owner_id="",
        freshness_hours=0,
        status=RollingFeatureViewProposalStatus.OPEN,
    )


class RollingFeatureViewProposalRule(Protocol):
    """A rule a rolling feature view proposal must pass. Check returns its problems, or none."""

    def check(self, item: RollingFeatureViewProposal) -> list[str]: ...


@dataclass
class RollingFeatureViewProposalRequiredCodeRule:
    message: str

    def check(self, item: RollingFeatureViewProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingFeatureViewProposalRequiredLabelRule:
    message: str

    def check(self, item: RollingFeatureViewProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingFeatureViewProposalRequiredPhoneRule:
    message: str

    def check(self, item: RollingFeatureViewProposal) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingFeatureViewProposalValidator:
    """Runs every rule of a rolling feature view proposal."""

    rules: list[RollingFeatureViewProposalRule]

    def validate(self, item: RollingFeatureViewProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingFeatureViewProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingFeatureViewProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_feature_view_proposal_validator() -> RollingFeatureViewProposalValidator:
    return RollingFeatureViewProposalValidator(
        rules=[RollingFeatureViewProposalRequiredCodeRule(message="rolling feature view proposal needs an entry"), RollingFeatureViewProposalRequiredLabelRule(message="rolling feature view proposal needs an entry"), RollingFeatureViewProposalRequiredPhoneRule(message="rolling feature view proposal needs this field")],
    )


class RollingFeatureViewProposalStore(Protocol):
    """Keeps rolling feature view proposals by code."""

    def find(self, code: str) -> RollingFeatureViewProposal | None: ...

    def save(self, item: RollingFeatureViewProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingFeatureViewProposal]: ...


@dataclass
class MemoryRollingFeatureViewProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingFeatureViewProposal]
    order: list[str]

    def find(self, code: str) -> RollingFeatureViewProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingFeatureViewProposal) -> None:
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

    def list(self) -> list[RollingFeatureViewProposal]:
        out: list[RollingFeatureViewProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_feature_view_proposal_store() -> RollingFeatureViewProposalStore:
    return MemoryRollingFeatureViewProposalStore(items={}, order=[])


@dataclass
class CachedRollingFeatureViewProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingFeatureViewProposalStore
    entries: dict[str, RollingFeatureViewProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingFeatureViewProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingFeatureViewProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingFeatureViewProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingFeatureViewProposal]:
        return self.inner.list()


def new_cached_rolling_feature_view_proposal_store(
    inner: MemoryRollingFeatureViewProposalStore,
    ttl: int,
    clock: Clock,
) -> RollingFeatureViewProposalStore:
    return CachedRollingFeatureViewProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingFeatureViewProposalQuery:
    """Selects rolling feature view proposals. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingFeatureViewProposal) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingFeatureViewProposal]) -> list[RollingFeatureViewProposal]:
        matched: list[RollingFeatureViewProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_feature_view_proposals(
    store: RollingFeatureViewProposalStore,
    query: RollingFeatureViewProposalQuery,
) -> list[RollingFeatureViewProposal]:
    return query.apply(store.list())


@dataclass
class RollingFeatureViewProposalReport:
    """Totals of rolling feature view proposals by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_rolling_feature_view_proposal_report(
    title: str,
    items: list[RollingFeatureViewProposal],
    clock: Clock,
) -> RollingFeatureViewProposalReport:
    groups: dict[str, list[RollingFeatureViewProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingFeatureViewProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RollingFeatureViewProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingFeatureViewProposalManager:
    """Moves rolling feature view proposals through their life cycle and keeps a journal of what it did."""

    store: RollingFeatureViewProposalStore
    validator: RollingFeatureViewProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling feature view proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingFeatureViewProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling feature view proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingFeatureViewProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_feature_view_proposal_manager(
    store: RollingFeatureViewProposalStore,
    clock: Clock,
) -> RollingFeatureViewProposalManager:
    return RollingFeatureViewProposalManager(
        store=store,
        validator=default_rolling_feature_view_proposal_validator(),
        clock=clock,
        journal=[],
    )


def rolling_feature_view_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def rolling_feature_view_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_feature_view_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20527.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20527.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_feature_view_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
