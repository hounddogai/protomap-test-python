"""Lenient schema drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class LenientSchemaDraftStatus(StrEnum):
    """Where a lenient schema draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientSchemaDraft:
    """A lenient schema draft as the schema team keeps it."""

    code: str
    title: str
    external_ref: str
    amount: float
    segment: str
    visible: bool
    threshold: float
    model_id: str
    archived: bool
    contact_email: str
    status: LenientSchemaDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaDraftStatus) -> bool:
        match self.status:
            case LenientSchemaDraftStatus.OPEN:
                match next_:
                    case LenientSchemaDraftStatus.IN_REVIEW | LenientSchemaDraftStatus.ARCHIVED:
                        return True
                return False
            case LenientSchemaDraftStatus.IN_REVIEW:
                return next_ == LenientSchemaDraftStatus.RESOLVED or next_ == LenientSchemaDraftStatus.ARCHIVED
            case LenientSchemaDraftStatus.RESOLVED:
                return next_ == LenientSchemaDraftStatus.ARCHIVED
            case LenientSchemaDraftStatus.REOPENED:
                return next_ == LenientSchemaDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientSchemaDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(self.threshold * self.amount, 2)

    def copy(self) -> LenientSchemaDraft:
        return LenientSchemaDraft(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            amount=self.amount,
            segment=self.segment,
            visible=self.visible,
            threshold=self.threshold,
            model_id=self.model_id,
            archived=self.archived,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_schema_draft(code: str, title: str) -> LenientSchemaDraft:
    """Starts a lenient schema draft in status open."""
    return LenientSchemaDraft(
        code=code,
        title=title,
        external_ref="",
        amount=0.0,
        segment="",
        visible=False,
        threshold=0.0,
        model_id="",
        archived=False,
        contact_email="",
        status=LenientSchemaDraftStatus.OPEN,
    )


class LenientSchemaDraftRule(Protocol):
    """A rule a lenient schema draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaDraft) -> list[str]: ...


@dataclass
class LenientSchemaDraftRequiredSegmentRule:
    message: str

    def check(self, item: LenientSchemaDraft) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientSchemaDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaDraftRequiredCodeRule:
    message: str

    def check(self, item: LenientSchemaDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaDraftAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientSchemaDraft) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSchemaDraftValidator:
    """Runs every rule of a lenient schema draft."""

    rules: list[LenientSchemaDraftRule]

    def validate(self, item: LenientSchemaDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSchemaDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_draft_validator() -> LenientSchemaDraftValidator:
    return LenientSchemaDraftValidator(
        rules=[LenientSchemaDraftRequiredSegmentRule(message="lenient schema draft needs an entry"), LenientSchemaDraftExternalRefLengthRule(max_length=64), LenientSchemaDraftRequiredCodeRule(message="lenient schema draft needs a value"), LenientSchemaDraftAmountRangeRule(min=3.1, max=3128.8)],
    )


class LenientSchemaDraftStore(Protocol):
    """Keeps lenient schema drafts by code."""

    def find(self, code: str) -> LenientSchemaDraft | None: ...

    def save(self, item: LenientSchemaDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSchemaDraft]: ...


@dataclass
class MemoryLenientSchemaDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSchemaDraft]
    order: list[str]

    def find(self, code: str) -> LenientSchemaDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSchemaDraft) -> None:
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

    def list(self) -> list[LenientSchemaDraft]:
        out: list[LenientSchemaDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schema_draft_store() -> LenientSchemaDraftStore:
    return MemoryLenientSchemaDraftStore(items={}, order=[])


@dataclass
class CachedLenientSchemaDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSchemaDraftStore
    entries: dict[str, LenientSchemaDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSchemaDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSchemaDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSchemaDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSchemaDraft]:
        return self.inner.list()


def new_cached_lenient_schema_draft_store(
    inner: MemoryLenientSchemaDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientSchemaDraftStore:
    return CachedLenientSchemaDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSchemaDraftQuery:
    """Selects lenient schema drafts. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSchemaDraft) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSchemaDraft]) -> list[LenientSchemaDraft]:
        matched: list[LenientSchemaDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schema_drafts(
    store: LenientSchemaDraftStore,
    query: LenientSchemaDraftQuery,
) -> list[LenientSchemaDraft]:
    return query.apply(store.list())


@dataclass
class LenientSchemaDraftView:
    """How screens and exports show a lenient schema draft."""

    code: str
    title: str
    external_ref_text: str
    amount: str
    segment: str
    visible: str
    threshold: str
    model_id: str
    archived: str
    contact_email: str
    status_label: str


def to_lenient_schema_draft_view(item: LenientSchemaDraft) -> LenientSchemaDraftView:
    return LenientSchemaDraftView(
        code=item.code,
        title=truncate(item.title, 80),
        external_ref_text=item.external_ref,
        amount=format(item.amount, ".2f"),
        segment=truncate(item.segment, 80),
        visible=f"{item.visible}",
        threshold=format(item.threshold, ".2f"),
        model_id=item.model_id,
        archived=f"{item.archived}",
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schema_draft_views(items: list[LenientSchemaDraft]) -> list[LenientSchemaDraftView]:
    views: list[LenientSchemaDraftView] = []
    for item in items:
        views.append(to_lenient_schema_draft_view(item))
    return views


def sum_lenient_schema_draft_view(view: LenientSchemaDraftView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    return parsed_amount + parsed_threshold


@dataclass
class LenientSchemaDraftCoordinator:
    """Moves lenient schema drafts through their life cycle and keeps a journal of what it did."""

    store: LenientSchemaDraftStore
    validator: LenientSchemaDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientSchemaDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientSchemaDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_lenient_schema_draft_coordinator(
    store: LenientSchemaDraftStore,
    clock: Clock,
) -> LenientSchemaDraftCoordinator:
    return LenientSchemaDraftCoordinator(
        store=store,
        validator=default_lenient_schema_draft_validator(),
        clock=clock,
        journal=[],
    )


def classify_lenient_schema_draft(score: float) -> str:
    """Names the band a lenient schema draft score falls in."""
    if score < 30.0:
        return "high"
    if score < 54.8:
        return "critical"
    if score < 54.9:
        return "medium"
    if score < 68.8:
        return "elevated"
    return "minimal"


def lenient_schema_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4718.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4718.0:
            break
        spent += amount
        accepted += 1
    return accepted
