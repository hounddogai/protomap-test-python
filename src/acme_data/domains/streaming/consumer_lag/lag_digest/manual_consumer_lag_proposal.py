"""Manual consumer lag proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualConsumerLagProposalStatus(StrEnum):
    """Where a manual consumer lag proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualConsumerLagProposal:
    """The record of a manual consumer lag proposal and its current status."""

    code: str
    title: str
    checksum: str
    quantity: int
    tags: list[str]
    external_ref: str
    name: str
    feature_name: str
    status: ManualConsumerLagProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsumerLagProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualConsumerLagProposalStatus) -> bool:
        match self.status:
            case ManualConsumerLagProposalStatus.PROPOSED:
                match next_:
                    case ManualConsumerLagProposalStatus.REJECTED:
                        return True
                return False
            case ManualConsumerLagProposalStatus.APPROVED:
                return next_ == ManualConsumerLagProposalStatus.REJECTED
            case ManualConsumerLagProposalStatus.REJECTED:
                return next_ == ManualConsumerLagProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualConsumerLagProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consumer lag proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual consumer lag proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ManualConsumerLagProposal:
        return ManualConsumerLagProposal(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            quantity=self.quantity,
            tags=self.tags,
            external_ref=self.external_ref,
            name=self.name,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_consumer_lag_proposal(code: str, title: str) -> ManualConsumerLagProposal:
    """Starts a manual consumer lag proposal in status proposed."""
    return ManualConsumerLagProposal(
        code=code,
        title=title,
        checksum="",
        quantity=0,
        tags=[],
        external_ref="",
        name="",
        feature_name="",
        status=ManualConsumerLagProposalStatus.PROPOSED,
    )


class ManualConsumerLagProposalRule(Protocol):
    """A rule a manual consumer lag proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsumerLagProposal) -> list[str]: ...


@dataclass
class ManualConsumerLagProposalRequiredChecksumRule:
    message: str

    def check(self, item: ManualConsumerLagProposal) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagProposalCodePrefixRule:
    prefix: str

    def check(self, item: ManualConsumerLagProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConsumerLagProposalTitleLengthRule:
    max_length: int

    def check(self, item: ManualConsumerLagProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsumerLagProposalRequiredCodeRule:
    message: str

    def check(self, item: ManualConsumerLagProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsumerLagProposalValidator:
    """Runs every rule of a manual consumer lag proposal."""

    rules: list[ManualConsumerLagProposalRule]

    def validate(self, item: ManualConsumerLagProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsumerLagProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsumerLagProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consumer_lag_proposal_validator() -> ManualConsumerLagProposalValidator:
    return ManualConsumerLagProposalValidator(
        rules=[ManualConsumerLagProposalRequiredChecksumRule(message="manual consumer lag proposal needs a value"), ManualConsumerLagProposalCodePrefixRule(prefix="OPS"), ManualConsumerLagProposalTitleLengthRule(max_length=64), ManualConsumerLagProposalRequiredCodeRule(message="manual consumer lag proposal needs this field")],
    )


class ManualConsumerLagProposalStore(Protocol):
    """Keeps manual consumer lag proposals by code."""

    def find(self, code: str) -> ManualConsumerLagProposal | None: ...

    def save(self, item: ManualConsumerLagProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsumerLagProposal]: ...


@dataclass
class MemoryManualConsumerLagProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsumerLagProposal]
    order: list[str]

    def find(self, code: str) -> ManualConsumerLagProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsumerLagProposal) -> None:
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

    def list(self) -> list[ManualConsumerLagProposal]:
        out: list[ManualConsumerLagProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consumer_lag_proposal_store() -> ManualConsumerLagProposalStore:
    return MemoryManualConsumerLagProposalStore(items={}, order=[])


@dataclass
class CachedManualConsumerLagProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsumerLagProposalStore
    entries: dict[str, ManualConsumerLagProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsumerLagProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsumerLagProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsumerLagProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsumerLagProposal]:
        return self.inner.list()


def new_cached_manual_consumer_lag_proposal_store(
    inner: MemoryManualConsumerLagProposalStore,
    ttl: int,
    clock: Clock,
) -> ManualConsumerLagProposalStore:
    return CachedManualConsumerLagProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsumerLagProposalQuery:
    """Selects manual consumer lag proposals. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsumerLagProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsumerLagProposal]) -> list[ManualConsumerLagProposal]:
        matched: list[ManualConsumerLagProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consumer_lag_proposals(
    store: ManualConsumerLagProposalStore,
    query: ManualConsumerLagProposalQuery,
) -> list[ManualConsumerLagProposal]:
    return query.apply(store.list())


@dataclass
class ManualConsumerLagProposalReport:
    """Totals of manual consumer lag proposals by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_consumer_lag_proposal_report(
    title: str,
    items: list[ManualConsumerLagProposal],
    clock: Clock,
) -> ManualConsumerLagProposalReport:
    groups: dict[str, list[ManualConsumerLagProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConsumerLagProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ManualConsumerLagProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualConsumerLagProposalWorkflow:
    """Moves manual consumer lag proposals through their life cycle and keeps a journal of what it did."""

    store: ManualConsumerLagProposalStore
    validator: ManualConsumerLagProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualConsumerLagProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual consumer lag proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualConsumerLagProposalStatus.WITHDRAWN)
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


def new_manual_consumer_lag_proposal_workflow(
    store: ManualConsumerLagProposalStore,
    clock: Clock,
) -> ManualConsumerLagProposalWorkflow:
    return ManualConsumerLagProposalWorkflow(
        store=store,
        validator=default_manual_consumer_lag_proposal_validator(),
        clock=clock,
        journal=[],
    )


def manual_consumer_lag_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1486.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1486.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_consumer_lag_proposal_code(code: str) -> str:
    """Puts a manual consumer lag proposal code in its canonical MCLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCLP-"):
        return clean
    return f"MCLP-{clean.replace(' ', '-')}"


def manual_consumer_lag_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
