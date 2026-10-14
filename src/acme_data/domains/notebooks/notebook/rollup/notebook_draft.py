"""Notebook drafts: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class NotebookDraftStatus(StrEnum):
    """Where a notebook draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookDraft:
    """A notebook draft as the notebook team keeps it."""

    code: str
    label: str
    source: str
    unit: str
    bytes_scanned: int
    status: NotebookDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookDraftStatus) -> bool:
        match self.status:
            case NotebookDraftStatus.PROPOSED:
                return next_ == NotebookDraftStatus.REJECTED
            case NotebookDraftStatus.APPROVED:
                match next_:
                    case NotebookDraftStatus.REJECTED | NotebookDraftStatus.WITHDRAWN:
                        return True
                return False
            case NotebookDraftStatus.REJECTED:
                return next_ == NotebookDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: NotebookDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> NotebookDraft:
        return NotebookDraft(
            code=self.code,
            label=self.label,
            source=self.source,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_notebook_draft(code: str, label: str) -> NotebookDraft:
    """Starts a notebook draft in status proposed."""
    return NotebookDraft(
        code=code,
        label=label,
        source="",
        unit="",
        bytes_scanned=0,
        status=NotebookDraftStatus.PROPOSED,
    )


class NotebookDraftRule(Protocol):
    """A rule a notebook draft must pass. Check returns its problems, or none."""

    def check(self, item: NotebookDraft) -> list[str]: ...


@dataclass
class NotebookDraftAllowedLabelRule:
    allowed: list[str]

    def check(self, item: NotebookDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class NotebookDraftCodeLengthRule:
    max_length: int

    def check(self, item: NotebookDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookDraftSourceLengthRule:
    max_length: int

    def check(self, item: NotebookDraft) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookDraftRequiredSourceRule:
    message: str

    def check(self, item: NotebookDraft) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookDraftRequiredLabelRule:
    message: str

    def check(self, item: NotebookDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookDraftValidator:
    """Runs every rule of a notebook draft."""

    rules: list[NotebookDraftRule]

    def validate(self, item: NotebookDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_draft_validator() -> NotebookDraftValidator:
    return NotebookDraftValidator(
        rules=[NotebookDraftAllowedLabelRule(allowed=[]), NotebookDraftCodeLengthRule(max_length=1000), NotebookDraftSourceLengthRule(max_length=64), NotebookDraftRequiredSourceRule(message="notebook draft needs this field"), NotebookDraftRequiredLabelRule(message="notebook draft needs an entry")],
    )


class NotebookDraftStore(Protocol):
    """Keeps notebook drafts by code."""

    def find(self, code: str) -> NotebookDraft | None: ...

    def save(self, item: NotebookDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookDraft]: ...


@dataclass
class MemoryNotebookDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookDraft]
    order: list[str]

    def find(self, code: str) -> NotebookDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookDraft) -> None:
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

    def list(self) -> list[NotebookDraft]:
        out: list[NotebookDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_draft_store() -> NotebookDraftStore:
    return MemoryNotebookDraftStore(items={}, order=[])


@dataclass
class CachedNotebookDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookDraftStore
    entries: dict[str, NotebookDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookDraft]:
        return self.inner.list()


def new_cached_notebook_draft_store(inner: MemoryNotebookDraftStore, ttl: int, clock: Clock) -> NotebookDraftStore:
    return CachedNotebookDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookDraftQuery:
    """Selects notebook drafts. Empty fields match all."""

    source: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookDraft]) -> list[NotebookDraft]:
        matched: list[NotebookDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_drafts(store: NotebookDraftStore, query: NotebookDraftQuery) -> list[NotebookDraft]:
    return query.apply(store.list())


@dataclass
class NotebookDraftDesk:
    """Moves notebook drafts through their life cycle and keeps a journal of what it did."""

    store: NotebookDraftStore
    validator: NotebookDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookDraftStatus.WITHDRAWN)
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


def new_notebook_draft_desk(store: NotebookDraftStore, clock: Clock) -> NotebookDraftDesk:
    return NotebookDraftDesk(store=store, validator=default_notebook_draft_validator(), clock=clock, journal=[])


def notebook_draft_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def notebook_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_notebook_draft_code(code: str) -> str:
    """Puts a notebook draft code in its canonical ND- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ND-"):
        return clean
    return f"ND-{clean.replace(' ', '-')}"


def notebook_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
