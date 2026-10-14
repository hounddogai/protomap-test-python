"""Certification drafts: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.review.certification_review import (
    CertificationReview,
    certification_review_weight,
)
from acme_data.domains.catalogops.glossary_term.assignment.adaptive_glossary_term_assignment import (
    adaptive_glossary_term_assignment_weight,
)
from acme_data.domains.catalogops.glossary_term.assignment.glossary_term_bundle import GlossaryTermBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationDraftStatus(StrEnum):
    """Where a certification draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationDraft:
    """A certification draft. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    reviewer: str
    sequence: int
    model_id: str
    phone: str
    column: str
    status: CertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationDraftStatus) -> bool:
        match self.status:
            case CertificationDraftStatus.PLANNED:
                match next_:
                    case CertificationDraftStatus.CANCELLED:
                        return True
                return False
            case CertificationDraftStatus.SCHEDULED:
                return next_ == CertificationDraftStatus.CANCELLED
            case CertificationDraftStatus.IN_PROGRESS:
                return next_ == CertificationDraftStatus.COMPLETED or next_ == CertificationDraftStatus.CANCELLED
            case CertificationDraftStatus.COMPLETED:
                match next_:
                    case CertificationDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.sequence) * self.amount, 2)

    def copy(self) -> CertificationDraft:
        return CertificationDraft(
            code=self.code,
            name=self.name,
            amount=self.amount,
            reviewer=self.reviewer,
            sequence=self.sequence,
            model_id=self.model_id,
            phone=self.phone,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_draft(code: str, name: str) -> CertificationDraft:
    """Starts a certification draft in status planned."""
    return CertificationDraft(
        code=code,
        name=name,
        amount=0.0,
        reviewer="",
        sequence=0,
        model_id="",
        phone="",
        column="",
        status=CertificationDraftStatus.PLANNED,
    )


class CertificationDraftRule(Protocol):
    """A rule a certification draft must pass. Check returns its problems, or none."""

    def check(self, item: CertificationDraft) -> list[str]: ...


@dataclass
class CertificationDraftRequiredCodeRule:
    message: str

    def check(self, item: CertificationDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDraftAmountRangeRule:
    min: float
    max: float

    def check(self, item: CertificationDraft) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationDraftRequiredNameRule:
    message: str

    def check(self, item: CertificationDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDraftRequiredReviewerRule:
    message: str

    def check(self, item: CertificationDraft) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDraftRequiredModelIdRule:
    message: str

    def check(self, item: CertificationDraft) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationDraftSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CertificationDraft) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationDraftValidator:
    """Runs every rule of a certification draft."""

    rules: list[CertificationDraftRule]

    def validate(self, item: CertificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_draft_validator() -> CertificationDraftValidator:
    return CertificationDraftValidator(
        rules=[CertificationDraftRequiredCodeRule(message="certification draft needs a value"), CertificationDraftAmountRangeRule(min=6.5, max=239.5), CertificationDraftRequiredNameRule(message="certification draft needs an entry"), CertificationDraftRequiredReviewerRule(message="certification draft needs a value"), CertificationDraftRequiredModelIdRule(message="certification draft needs a value"), CertificationDraftSequenceRangeRule(min=16, max=86400)],
    )


class CertificationDraftStore(Protocol):
    """Keeps certification drafts by code."""

    def find(self, code: str) -> CertificationDraft | None: ...

    def save(self, item: CertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationDraft]: ...


@dataclass
class MemoryCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationDraft]
    order: list[str]

    def find(self, code: str) -> CertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationDraft) -> None:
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

    def list(self) -> list[CertificationDraft]:
        out: list[CertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_draft_store() -> CertificationDraftStore:
    return MemoryCertificationDraftStore(items={}, order=[])


@dataclass
class CachedCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationDraftStore
    entries: dict[str, CertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationDraft]:
        return self.inner.list()


def new_cached_certification_draft_store(
    inner: MemoryCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> CertificationDraftStore:
    return CachedCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationDraftQuery:
    """Selects certification drafts. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationDraft]) -> list[CertificationDraft]:
        matched: list[CertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_drafts(
    store: CertificationDraftStore,
    query: CertificationDraftQuery,
) -> list[CertificationDraft]:
    return query.apply(store.list())


@dataclass
class CertificationDraftView:
    """How screens and exports show a certification draft."""

    code: str
    name: str
    amount_text: str
    reviewer_text: str
    sequence: str
    model_id: str
    phone: str
    column: str
    status_label: str


def to_certification_draft_view(item: CertificationDraft) -> CertificationDraftView:
    return CertificationDraftView(
        code=truncate(item.code, 64),
        name=item.name,
        amount_text=format(item.amount, ".2f"),
        reviewer_text=truncate(item.reviewer, 120),
        sequence=str(item.sequence),
        model_id=item.model_id,
        phone=item.phone,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_certification_draft_views(items: list[CertificationDraft]) -> list[CertificationDraftView]:
    views: list[CertificationDraftView] = []
    for item in items:
        views.append(to_certification_draft_view(item))
    return views


def sum_certification_draft_view(view: CertificationDraftView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_sequence = int(view.sequence)
    return parsed_amount + float(parsed_sequence)


@dataclass
class CertificationDraftReport:
    """Totals of certification drafts by name."""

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


def build_certification_draft_report(
    title: str,
    items: list[CertificationDraft],
    clock: Clock,
) -> CertificationDraftReport:
    groups: dict[str, list[CertificationDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CertificationDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationDraftService:
    """Moves certification drafts through their life cycle and keeps a journal of what it did."""

    store: CertificationDraftStore
    validator: CertificationDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_certification_draft_service(store: CertificationDraftStore, clock: Clock) -> CertificationDraftService:
    return CertificationDraftService(
        store=store,
        validator=default_certification_draft_validator(),
        clock=clock,
        journal=[],
    )


def certification_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_certification_draft_code(code: str) -> str:
    """Puts a certification draft code in its canonical CD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CD-"):
        return clean
    return f"CD-{clean.replace(' ', '-')}"


def summarize_glossary_term_bundles_for_draft(items: list[GlossaryTermBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_certification_drafts_from_bundle(items: list[GlossaryTermBundle]) -> list[CertificationDraft]:
    out: list[CertificationDraft] = []
    for item in items:
        derived = new_certification_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_certification_draft(item: CertificationDraft) -> float:
    return adaptive_glossary_term_assignment_weight(2, True)


def summarize_certification_reviews_for_draft(items: list[CertificationReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_certification_drafts_from_review(items: list[CertificationReview]) -> list[CertificationDraft]:
    out: list[CertificationDraft] = []
    for item in items:
        derived = new_certification_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_certification_draft(item: CertificationDraft) -> float:
    return certification_review_weight(7, True)
