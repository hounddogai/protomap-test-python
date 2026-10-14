"""Pending feature view proposals: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_milestone.capped_shadow_segment import CappedShadowSegment
from acme_data.domains.mlops.shadow.shadow_milestone.pending_shadow_window import pending_shadow_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingFeatureViewProposalStatus(StrEnum):
    """Where a pending feature view proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingFeatureViewProposal:
    """A pending feature view proposal. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    source: str
    partition: str
    job_id: str
    quantity: int
    status: PendingFeatureViewProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingFeatureViewProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingFeatureViewProposalStatus) -> bool:
        match self.status:
            case PendingFeatureViewProposalStatus.PROPOSED:
                match next_:
                    case PendingFeatureViewProposalStatus.WITHDRAWN:
                        return True
                return False
            case PendingFeatureViewProposalStatus.APPROVED:
                return next_ == PendingFeatureViewProposalStatus.REJECTED
            case PendingFeatureViewProposalStatus.REJECTED:
                match next_:
                    case PendingFeatureViewProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingFeatureViewProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending feature view proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending feature view proposal'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> PendingFeatureViewProposal:
        return PendingFeatureViewProposal(
            code=self.code,
            label=self.label,
            description=self.description,
            source=self.source,
            partition=self.partition,
            job_id=self.job_id,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_feature_view_proposal(code: str, label: str) -> PendingFeatureViewProposal:
    """Starts a pending feature view proposal in status proposed."""
    return PendingFeatureViewProposal(
        code=code,
        label=label,
        description="",
        source="",
        partition="",
        job_id="",
        quantity=0,
        status=PendingFeatureViewProposalStatus.PROPOSED,
    )


class PendingFeatureViewProposalRule(Protocol):
    """A rule a pending feature view proposal must pass. Check returns its problems, or none."""

    def check(self, item: PendingFeatureViewProposal) -> list[str]: ...


@dataclass
class PendingFeatureViewProposalSourceLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewProposal) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewProposalLabelLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewProposalCodePrefixRule:
    prefix: str

    def check(self, item: PendingFeatureViewProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingFeatureViewProposalRequiredDescriptionRule:
    message: str

    def check(self, item: PendingFeatureViewProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingFeatureViewProposalRequiredCodeRule:
    message: str

    def check(self, item: PendingFeatureViewProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingFeatureViewProposalValidator:
    """Runs every rule of a pending feature view proposal."""

    rules: list[PendingFeatureViewProposalRule]

    def validate(self, item: PendingFeatureViewProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingFeatureViewProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingFeatureViewProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_feature_view_proposal_validator() -> PendingFeatureViewProposalValidator:
    return PendingFeatureViewProposalValidator(
        rules=[PendingFeatureViewProposalSourceLengthRule(max_length=16), PendingFeatureViewProposalLabelLengthRule(max_length=120), PendingFeatureViewProposalCodePrefixRule(prefix="OPS"), PendingFeatureViewProposalRequiredDescriptionRule(message="pending feature view proposal needs an entry"), PendingFeatureViewProposalRequiredCodeRule(message="pending feature view proposal needs a value")],
    )


class PendingFeatureViewProposalStore(Protocol):
    """Keeps pending feature view proposals by code."""

    def find(self, code: str) -> PendingFeatureViewProposal | None: ...

    def save(self, item: PendingFeatureViewProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingFeatureViewProposal]: ...


@dataclass
class MemoryPendingFeatureViewProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingFeatureViewProposal]
    order: list[str]

    def find(self, code: str) -> PendingFeatureViewProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingFeatureViewProposal) -> None:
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

    def list(self) -> list[PendingFeatureViewProposal]:
        out: list[PendingFeatureViewProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_feature_view_proposal_store() -> PendingFeatureViewProposalStore:
    return MemoryPendingFeatureViewProposalStore(items={}, order=[])


@dataclass
class CachedPendingFeatureViewProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingFeatureViewProposalStore
    entries: dict[str, PendingFeatureViewProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingFeatureViewProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingFeatureViewProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingFeatureViewProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingFeatureViewProposal]:
        return self.inner.list()


def new_cached_pending_feature_view_proposal_store(
    inner: MemoryPendingFeatureViewProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingFeatureViewProposalStore:
    return CachedPendingFeatureViewProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingFeatureViewProposalQuery:
    """Selects pending feature view proposals. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingFeatureViewProposal) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingFeatureViewProposal]) -> list[PendingFeatureViewProposal]:
        matched: list[PendingFeatureViewProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_feature_view_proposals(
    store: PendingFeatureViewProposalStore,
    query: PendingFeatureViewProposalQuery,
) -> list[PendingFeatureViewProposal]:
    return query.apply(store.list())


@dataclass
class PendingFeatureViewProposalView:
    """How screens and exports show a pending feature view proposal."""

    code: str
    label: str
    description_text: str
    source_text: str
    partition: str
    job_id_text: str
    quantity: str
    status_label: str


def to_pending_feature_view_proposal_view(item: PendingFeatureViewProposal) -> PendingFeatureViewProposalView:
    return PendingFeatureViewProposalView(
        code=item.code,
        label=item.label,
        description_text=item.description,
        source_text=truncate(item.source, 40),
        partition=item.partition,
        job_id_text=item.job_id,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_pending_feature_view_proposal_views(
    items: list[PendingFeatureViewProposal],
) -> list[PendingFeatureViewProposalView]:
    views: list[PendingFeatureViewProposalView] = []
    for item in items:
        views.append(to_pending_feature_view_proposal_view(item))
    return views


def sum_pending_feature_view_proposal_view(view: PendingFeatureViewProposalView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class PendingFeatureViewProposalReport:
    """Totals of pending feature view proposals by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_pending_feature_view_proposal_report(
    title: str,
    items: list[PendingFeatureViewProposal],
    clock: Clock,
) -> PendingFeatureViewProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingFeatureViewProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingFeatureViewProposalDesk:
    """Moves pending feature view proposals through their life cycle and keeps a journal of what it did."""

    store: PendingFeatureViewProposalStore
    validator: PendingFeatureViewProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingFeatureViewProposalStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingFeatureViewProposalStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_pending_feature_view_proposal_desk(
    store: PendingFeatureViewProposalStore,
    clock: Clock,
) -> PendingFeatureViewProposalDesk:
    return PendingFeatureViewProposalDesk(
        store=store,
        validator=default_pending_feature_view_proposal_validator(),
        clock=clock,
        journal=[],
    )


def pending_feature_view_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98547.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98547.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_feature_view_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_pending_feature_view_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_shadow_segments_for_proposal(items: list[CappedShadowSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_feature_view_proposals_from_segment(
    items: list[CappedShadowSegment],
) -> list[PendingFeatureViewProposal]:
    out: list[PendingFeatureViewProposal] = []
    for item in items:
        derived = new_pending_feature_view_proposal(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_pending_feature_view_proposal(item: PendingFeatureViewProposal) -> str:
    return pending_shadow_window_bucket(item.measured_value())
