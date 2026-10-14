"""Primary quarantine proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQuarantineProposalStatus(StrEnum):
    """Where a primary quarantine proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryQuarantineProposal:
    """One primary quarantine proposal, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    feature_name: str
    retries: int
    status: PrimaryQuarantineProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQuarantineProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQuarantineProposalStatus) -> bool:
        match self.status:
            case PrimaryQuarantineProposalStatus.IDLE:
                match next_:
                    case PrimaryQuarantineProposalStatus.DRAINING:
                        return True
                return False
            case PrimaryQuarantineProposalStatus.WARMING:
                match next_:
                    case PrimaryQuarantineProposalStatus.STOPPED:
                        return True
                return False
            case PrimaryQuarantineProposalStatus.READY:
                match next_:
                    case PrimaryQuarantineProposalStatus.DRAINING | PrimaryQuarantineProposalStatus.STOPPED:
                        return True
                return False
            case PrimaryQuarantineProposalStatus.DRAINING:
                match next_:
                    case PrimaryQuarantineProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQuarantineProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary quarantine proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> PrimaryQuarantineProposal:
        return PrimaryQuarantineProposal(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_quarantine_proposal(code: str, label: str) -> PrimaryQuarantineProposal:
    """Starts a primary quarantine proposal in status idle."""
    return PrimaryQuarantineProposal(
        code=code,
        label=label,
        external_ref="",
        feature_name="",
        retries=0,
        status=PrimaryQuarantineProposalStatus.IDLE,
    )


class PrimaryQuarantineProposalRule(Protocol):
    """A rule a primary quarantine proposal must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQuarantineProposal) -> list[str]: ...


@dataclass
class PrimaryQuarantineProposalCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryQuarantineProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQuarantineProposalRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQuarantineProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQuarantineProposalLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQuarantineProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQuarantineProposalRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryQuarantineProposal) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQuarantineProposalRequiredLabelRule:
    message: str

    def check(self, item: PrimaryQuarantineProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQuarantineProposalValidator:
    """Runs every rule of a primary quarantine proposal."""

    rules: list[PrimaryQuarantineProposalRule]

    def validate(self, item: PrimaryQuarantineProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQuarantineProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQuarantineProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_quarantine_proposal_validator() -> PrimaryQuarantineProposalValidator:
    return PrimaryQuarantineProposalValidator(
        rules=[PrimaryQuarantineProposalCodeLengthRule(max_length=64), PrimaryQuarantineProposalRequiredCodeRule(message="primary quarantine proposal needs an entry"), PrimaryQuarantineProposalLabelLengthRule(max_length=80), PrimaryQuarantineProposalRequiredExternalRefRule(message="primary quarantine proposal needs an entry"), PrimaryQuarantineProposalRequiredLabelRule(message="primary quarantine proposal needs an entry")],
    )


class PrimaryQuarantineProposalStore(Protocol):
    """Keeps primary quarantine proposals by code."""

    def find(self, code: str) -> PrimaryQuarantineProposal | None: ...

    def save(self, item: PrimaryQuarantineProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQuarantineProposal]: ...


@dataclass
class MemoryPrimaryQuarantineProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQuarantineProposal]
    order: list[str]

    def find(self, code: str) -> PrimaryQuarantineProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQuarantineProposal) -> None:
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

    def list(self) -> list[PrimaryQuarantineProposal]:
        out: list[PrimaryQuarantineProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_quarantine_proposal_store() -> PrimaryQuarantineProposalStore:
    return MemoryPrimaryQuarantineProposalStore(items={}, order=[])


@dataclass
class CachedPrimaryQuarantineProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQuarantineProposalStore
    entries: dict[str, PrimaryQuarantineProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQuarantineProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQuarantineProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQuarantineProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQuarantineProposal]:
        return self.inner.list()


def new_cached_primary_quarantine_proposal_store(
    inner: MemoryPrimaryQuarantineProposalStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQuarantineProposalStore:
    return CachedPrimaryQuarantineProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQuarantineProposalQuery:
    """Selects primary quarantine proposals. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQuarantineProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQuarantineProposal]) -> list[PrimaryQuarantineProposal]:
        matched: list[PrimaryQuarantineProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_quarantine_proposals(
    store: PrimaryQuarantineProposalStore,
    query: PrimaryQuarantineProposalQuery,
) -> list[PrimaryQuarantineProposal]:
    return query.apply(store.list())


@dataclass
class PrimaryQuarantineProposalReport:
    """Totals of primary quarantine proposals by label."""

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


def build_primary_quarantine_proposal_report(
    title: str,
    items: list[PrimaryQuarantineProposal],
    clock: Clock,
) -> PrimaryQuarantineProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQuarantineProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQuarantineProposalDesk:
    """Moves primary quarantine proposals through their life cycle and keeps a journal of what it did."""

    store: PrimaryQuarantineProposalStore
    validator: PrimaryQuarantineProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary quarantine proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQuarantineProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary quarantine proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQuarantineProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_primary_quarantine_proposal_desk(
    store: PrimaryQuarantineProposalStore,
    clock: Clock,
) -> PrimaryQuarantineProposalDesk:
    return PrimaryQuarantineProposalDesk(
        store=store,
        validator=default_primary_quarantine_proposal_validator(),
        clock=clock,
        journal=[],
    )


def primary_quarantine_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_primary_quarantine_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
