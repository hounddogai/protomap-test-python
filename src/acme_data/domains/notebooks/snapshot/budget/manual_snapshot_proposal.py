"""Manual snapshot proposals: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualSnapshotProposalStatus(StrEnum):
    """Where a manual snapshot proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualSnapshotProposal:
    """A manual snapshot proposal as the snapshot team keeps it."""

    code: str
    title: str
    contact_email: str
    model_id: str
    bytes_scanned: int
    revision: int
    sequence: int
    expires_at: int
    label: str
    status: ManualSnapshotProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSnapshotProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualSnapshotProposalStatus) -> bool:
        match self.status:
            case ManualSnapshotProposalStatus.REQUESTED:
                return next_ == ManualSnapshotProposalStatus.GRANTED or next_ == ManualSnapshotProposalStatus.REVOKED
            case ManualSnapshotProposalStatus.GRANTED:
                return next_ == ManualSnapshotProposalStatus.EXPIRED
            case ManualSnapshotProposalStatus.REVOKED:
                match next_:
                    case ManualSnapshotProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualSnapshotProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual snapshot proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) - float(self.expires_at), 2)

    def copy(self) -> ManualSnapshotProposal:
        return ManualSnapshotProposal(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            model_id=self.model_id,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            sequence=self.sequence,
            expires_at=self.expires_at,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_snapshot_proposal(code: str, title: str) -> ManualSnapshotProposal:
    """Starts a manual snapshot proposal in status requested."""
    return ManualSnapshotProposal(
        code=code,
        title=title,
        contact_email="",
        model_id="",
        bytes_scanned=0,
        revision=0,
        sequence=0,
        expires_at=0,
        label="",
        status=ManualSnapshotProposalStatus.REQUESTED,
    )


class ManualSnapshotProposalRule(Protocol):
    """A rule a manual snapshot proposal must pass. Check returns its problems, or none."""

    def check(self, item: ManualSnapshotProposal) -> list[str]: ...


@dataclass
class ManualSnapshotProposalSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSnapshotProposalRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ManualSnapshotProposalExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualSnapshotProposalContactEmailLengthRule:
    max_length: int

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSnapshotProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ManualSnapshotProposalCodeLengthRule:
    max_length: int

    def check(self, item: ManualSnapshotProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualSnapshotProposalValidator:
    """Runs every rule of a manual snapshot proposal."""

    rules: list[ManualSnapshotProposalRule]

    def validate(self, item: ManualSnapshotProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSnapshotProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSnapshotProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_snapshot_proposal_validator() -> ManualSnapshotProposalValidator:
    return ManualSnapshotProposalValidator(
        rules=[ManualSnapshotProposalSequenceRangeRule(min=32, max=64), ManualSnapshotProposalRevisionRangeRule(min=16, max=16), ManualSnapshotProposalExpiresAtRangeRule(min=80, max=86400), ManualSnapshotProposalContactEmailLengthRule(max_length=86400), ManualSnapshotProposalAllowedCodeRule(allowed=[]), ManualSnapshotProposalCodeLengthRule(max_length=32)],
    )


class ManualSnapshotProposalStore(Protocol):
    """Keeps manual snapshot proposals by code."""

    def find(self, code: str) -> ManualSnapshotProposal | None: ...

    def save(self, item: ManualSnapshotProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSnapshotProposal]: ...


@dataclass
class MemoryManualSnapshotProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSnapshotProposal]
    order: list[str]

    def find(self, code: str) -> ManualSnapshotProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSnapshotProposal) -> None:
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

    def list(self) -> list[ManualSnapshotProposal]:
        out: list[ManualSnapshotProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_snapshot_proposal_store() -> ManualSnapshotProposalStore:
    return MemoryManualSnapshotProposalStore(items={}, order=[])


@dataclass
class CachedManualSnapshotProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSnapshotProposalStore
    entries: dict[str, ManualSnapshotProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSnapshotProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSnapshotProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSnapshotProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSnapshotProposal]:
        return self.inner.list()


def new_cached_manual_snapshot_proposal_store(
    inner: MemoryManualSnapshotProposalStore,
    ttl: int,
    clock: Clock,
) -> ManualSnapshotProposalStore:
    return CachedManualSnapshotProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSnapshotProposalQuery:
    """Selects manual snapshot proposals. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSnapshotProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSnapshotProposal]) -> list[ManualSnapshotProposal]:
        matched: list[ManualSnapshotProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_snapshot_proposals(
    store: ManualSnapshotProposalStore,
    query: ManualSnapshotProposalQuery,
) -> list[ManualSnapshotProposal]:
    return query.apply(store.list())


@dataclass
class ManualSnapshotProposalView:
    """How screens and exports show a manual snapshot proposal."""

    code: str
    title: str
    contact_email: str
    model_id: str
    bytes_scanned: str
    revision_text: str
    sequence_text: str
    expires_at: str
    label_text: str
    status_label: str


def to_manual_snapshot_proposal_view(item: ManualSnapshotProposal) -> ManualSnapshotProposalView:
    return ManualSnapshotProposalView(
        code=item.code,
        title=item.title,
        contact_email=item.contact_email,
        model_id=item.model_id,
        bytes_scanned=str(item.bytes_scanned),
        revision_text=str(item.revision),
        sequence_text=str(item.sequence),
        expires_at=str(item.expires_at),
        label_text=truncate(item.label, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_snapshot_proposal_views(items: list[ManualSnapshotProposal]) -> list[ManualSnapshotProposalView]:
    views: list[ManualSnapshotProposalView] = []
    for item in items:
        views.append(to_manual_snapshot_proposal_view(item))
    return views


def sum_manual_snapshot_proposal_view(view: ManualSnapshotProposalView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_revision = int(view.revision_text)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_bytes_scanned) + float(parsed_revision) + float(parsed_sequence)


@dataclass
class ManualSnapshotProposalReport:
    """Totals of manual snapshot proposals by title."""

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


def build_manual_snapshot_proposal_report(
    title: str,
    items: list[ManualSnapshotProposal],
    clock: Clock,
) -> ManualSnapshotProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualSnapshotProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualSnapshotProposalCoordinator:
    """Moves manual snapshot proposals through their life cycle and keeps a journal of what it did."""

    store: ManualSnapshotProposalStore
    validator: ManualSnapshotProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSnapshotProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSnapshotProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_snapshot_proposal_coordinator(
    store: ManualSnapshotProposalStore,
    clock: Clock,
) -> ManualSnapshotProposalCoordinator:
    return ManualSnapshotProposalCoordinator(
        store=store,
        validator=default_manual_snapshot_proposal_validator(),
        clock=clock,
        journal=[],
    )


def merge_manual_snapshot_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_snapshot_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86281.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86281.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_snapshot_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_snapshot_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
