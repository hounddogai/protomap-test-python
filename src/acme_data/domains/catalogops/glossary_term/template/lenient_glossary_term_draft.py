"""Lenient glossary term drafts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientGlossaryTermDraftStatus(StrEnum):
    """Where a lenient glossary term draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientGlossaryTermDraft:
    """A lenient glossary term draft as the glossary term team keeps it."""

    code: str
    name: str
    amount: float
    country: str
    summary: str
    limit: int
    visible: bool
    phone: str
    capacity: int
    updated_at: int
    status: LenientGlossaryTermDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermDraftStatus) -> bool:
        match self.status:
            case LenientGlossaryTermDraftStatus.PROPOSED:
                return next_ == LenientGlossaryTermDraftStatus.REJECTED
            case LenientGlossaryTermDraftStatus.APPROVED:
                return next_ == LenientGlossaryTermDraftStatus.WITHDRAWN
            case LenientGlossaryTermDraftStatus.REJECTED:
                match next_:
                    case LenientGlossaryTermDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient glossary term draft'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) - self.amount, 2)

    def copy(self) -> LenientGlossaryTermDraft:
        return LenientGlossaryTermDraft(
            code=self.code,
            name=self.name,
            amount=self.amount,
            country=self.country,
            summary=self.summary,
            limit=self.limit,
            visible=self.visible,
            phone=self.phone,
            capacity=self.capacity,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_glossary_term_draft(code: str, name: str) -> LenientGlossaryTermDraft:
    """Starts a lenient glossary term draft in status proposed."""
    return LenientGlossaryTermDraft(
        code=code,
        name=name,
        amount=0.0,
        country="",
        summary="",
        limit=0,
        visible=False,
        phone="",
        capacity=0,
        updated_at=0,
        status=LenientGlossaryTermDraftStatus.PROPOSED,
    )


class LenientGlossaryTermDraftRule(Protocol):
    """A rule a lenient glossary term draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermDraft) -> list[str]: ...


@dataclass
class LenientGlossaryTermDraftAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientGlossaryTermDraft) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermDraftCodeLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermDraftUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermDraft) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermDraftCountryLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: LenientGlossaryTermDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class LenientGlossaryTermDraftValidator:
    """Runs every rule of a lenient glossary term draft."""

    rules: list[LenientGlossaryTermDraftRule]

    def validate(self, item: LenientGlossaryTermDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientGlossaryTermDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_draft_validator() -> LenientGlossaryTermDraftValidator:
    return LenientGlossaryTermDraftValidator(
        rules=[LenientGlossaryTermDraftAmountRangeRule(min=3.1, max=3316.1), LenientGlossaryTermDraftCodeLengthRule(max_length=16), LenientGlossaryTermDraftUpdatedAtRangeRule(min=80, max=86400), LenientGlossaryTermDraftCountryLengthRule(max_length=120), LenientGlossaryTermDraftAllowedNameRule(allowed=["manual", "pending", "batched"])],
    )


class LenientGlossaryTermDraftStore(Protocol):
    """Keeps lenient glossary term drafts by code."""

    def find(self, code: str) -> LenientGlossaryTermDraft | None: ...

    def save(self, item: LenientGlossaryTermDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGlossaryTermDraft]: ...


@dataclass
class MemoryLenientGlossaryTermDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGlossaryTermDraft]
    order: list[str]

    def find(self, code: str) -> LenientGlossaryTermDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGlossaryTermDraft) -> None:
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

    def list(self) -> list[LenientGlossaryTermDraft]:
        out: list[LenientGlossaryTermDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_glossary_term_draft_store() -> LenientGlossaryTermDraftStore:
    return MemoryLenientGlossaryTermDraftStore(items={}, order=[])


@dataclass
class CachedLenientGlossaryTermDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGlossaryTermDraftStore
    entries: dict[str, LenientGlossaryTermDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGlossaryTermDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGlossaryTermDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGlossaryTermDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGlossaryTermDraft]:
        return self.inner.list()


def new_cached_lenient_glossary_term_draft_store(
    inner: MemoryLenientGlossaryTermDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientGlossaryTermDraftStore:
    return CachedLenientGlossaryTermDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGlossaryTermDraftQuery:
    """Selects lenient glossary term drafts. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGlossaryTermDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGlossaryTermDraft]) -> list[LenientGlossaryTermDraft]:
        matched: list[LenientGlossaryTermDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_glossary_term_drafts(
    store: LenientGlossaryTermDraftStore,
    query: LenientGlossaryTermDraftQuery,
) -> list[LenientGlossaryTermDraft]:
    return query.apply(store.list())


@dataclass
class LenientGlossaryTermDraftReport:
    """Totals of lenient glossary term drafts by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_glossary_term_draft_report(
    title: str,
    items: list[LenientGlossaryTermDraft],
    clock: Clock,
) -> LenientGlossaryTermDraftReport:
    groups: dict[str, list[LenientGlossaryTermDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGlossaryTermDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return LenientGlossaryTermDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGlossaryTermDraftWorkflow:
    """Moves lenient glossary term drafts through their life cycle and keeps a journal of what it did."""

    store: LenientGlossaryTermDraftStore
    validator: LenientGlossaryTermDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGlossaryTermDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGlossaryTermDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_lenient_glossary_term_draft_workflow(
    store: LenientGlossaryTermDraftStore,
    clock: Clock,
) -> LenientGlossaryTermDraftWorkflow:
    return LenientGlossaryTermDraftWorkflow(
        store=store,
        validator=default_lenient_glossary_term_draft_validator(),
        clock=clock,
        journal=[],
    )


def merge_lenient_glossary_term_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_glossary_term_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_lenient_glossary_term_draft_code(code: str) -> str:
    """Puts a lenient glossary term draft code in its canonical LGTD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTD-"):
        return clean
    return f"LGTD-{clean.replace(' ', '-')}"


def lenient_glossary_term_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99930.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99930.0:
            break
        spent += amount
        accepted += 1
    return accepted
