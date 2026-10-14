"""Strict purpose drafts: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.metric.fallback_audit_cycle import (
    FallbackAuditCycle,
    normalize_fallback_audit_cycle_code,
)
from acme_data.domains.governance.retention.group.adaptive_retention_record import (
    normalize_adaptive_retention_record_code,
)
from acme_data.domains.governance.retention.group.scheduled_retention_group import ScheduledRetentionGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictPurposeDraftStatus(StrEnum):
    """Where a strict purpose draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictPurposeDraft:
    """The record of a strict purpose draft and its current status."""

    code: str
    title: str
    pinned: bool
    score: float
    contact_email: str
    name: str
    status: StrictPurposeDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPurposeDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictPurposeDraftStatus) -> bool:
        match self.status:
            case StrictPurposeDraftStatus.DRAFT:
                match next_:
                    case StrictPurposeDraftStatus.ACTIVE:
                        return True
                return False
            case StrictPurposeDraftStatus.PENDING:
                match next_:
                    case StrictPurposeDraftStatus.ACTIVE | StrictPurposeDraftStatus.SUSPENDED:
                        return True
                return False
            case StrictPurposeDraftStatus.ACTIVE:
                match next_:
                    case StrictPurposeDraftStatus.CLOSED:
                        return True
                return False
            case StrictPurposeDraftStatus.SUSPENDED:
                return next_ == StrictPurposeDraftStatus.CLOSED
        return False

    def move_to(self, next_: StrictPurposeDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict purpose draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> StrictPurposeDraft:
        return StrictPurposeDraft(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            score=self.score,
            contact_email=self.contact_email,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_purpose_draft(code: str, title: str) -> StrictPurposeDraft:
    """Starts a strict purpose draft in status draft."""
    return StrictPurposeDraft(
        code=code,
        title=title,
        pinned=False,
        score=0.0,
        contact_email="",
        name="",
        status=StrictPurposeDraftStatus.DRAFT,
    )


class StrictPurposeDraftRule(Protocol):
    """A rule a strict purpose draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictPurposeDraft) -> list[str]: ...


@dataclass
class StrictPurposeDraftNameLengthRule:
    max_length: int

    def check(self, item: StrictPurposeDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPurposeDraftRequiredCodeRule:
    message: str

    def check(self, item: StrictPurposeDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPurposeDraftPinnedGuardRule:
    limit: float

    def check(self, item: StrictPurposeDraft) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictPurposeDraftContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictPurposeDraft) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPurposeDraftRequiredContactEmailRule:
    message: str

    def check(self, item: StrictPurposeDraft) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPurposeDraftCodePrefixRule:
    prefix: str

    def check(self, item: StrictPurposeDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictPurposeDraftValidator:
    """Runs every rule of a strict purpose draft."""

    rules: list[StrictPurposeDraftRule]

    def validate(self, item: StrictPurposeDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictPurposeDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictPurposeDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_purpose_draft_validator() -> StrictPurposeDraftValidator:
    return StrictPurposeDraftValidator(
        rules=[StrictPurposeDraftNameLengthRule(max_length=86400), StrictPurposeDraftRequiredCodeRule(message="strict purpose draft needs an entry"), StrictPurposeDraftPinnedGuardRule(limit=3.1), StrictPurposeDraftContactEmailLengthRule(max_length=64), StrictPurposeDraftRequiredContactEmailRule(message="strict purpose draft needs an entry"), StrictPurposeDraftCodePrefixRule(prefix="REF")],
    )


class StrictPurposeDraftStore(Protocol):
    """Keeps strict purpose drafts by code."""

    def find(self, code: str) -> StrictPurposeDraft | None: ...

    def save(self, item: StrictPurposeDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictPurposeDraft]: ...


@dataclass
class MemoryStrictPurposeDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictPurposeDraft]
    order: list[str]

    def find(self, code: str) -> StrictPurposeDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictPurposeDraft) -> None:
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

    def list(self) -> list[StrictPurposeDraft]:
        out: list[StrictPurposeDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_purpose_draft_store() -> StrictPurposeDraftStore:
    return MemoryStrictPurposeDraftStore(items={}, order=[])


@dataclass
class CachedStrictPurposeDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictPurposeDraftStore
    entries: dict[str, StrictPurposeDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictPurposeDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictPurposeDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictPurposeDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictPurposeDraft]:
        return self.inner.list()


def new_cached_strict_purpose_draft_store(
    inner: MemoryStrictPurposeDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictPurposeDraftStore:
    return CachedStrictPurposeDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictPurposeDraftQuery:
    """Selects strict purpose drafts. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictPurposeDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictPurposeDraft]) -> list[StrictPurposeDraft]:
        matched: list[StrictPurposeDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_purpose_drafts(
    store: StrictPurposeDraftStore,
    query: StrictPurposeDraftQuery,
) -> list[StrictPurposeDraft]:
    return query.apply(store.list())


@dataclass
class StrictPurposeDraftView:
    """How screens and exports show a strict purpose draft."""

    code: str
    title_text: str
    pinned: str
    score: str
    contact_email: str
    name_text: str
    status_label: str


def to_strict_purpose_draft_view(item: StrictPurposeDraft) -> StrictPurposeDraftView:
    return StrictPurposeDraftView(
        code=item.code,
        title_text=item.title,
        pinned=f"{item.pinned}",
        score=format(item.score, ".2f"),
        contact_email=item.contact_email,
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_strict_purpose_draft_views(items: list[StrictPurposeDraft]) -> list[StrictPurposeDraftView]:
    views: list[StrictPurposeDraftView] = []
    for item in items:
        views.append(to_strict_purpose_draft_view(item))
    return views


def sum_strict_purpose_draft_view(view: StrictPurposeDraftView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class StrictPurposeDraftDesk:
    """Moves strict purpose drafts through their life cycle and keeps a journal of what it did."""

    store: StrictPurposeDraftStore
    validator: StrictPurposeDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict purpose draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictPurposeDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict purpose draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictPurposeDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_purpose_draft_desk(store: StrictPurposeDraftStore, clock: Clock) -> StrictPurposeDraftDesk:
    return StrictPurposeDraftDesk(
        store=store,
        validator=default_strict_purpose_draft_validator(),
        clock=clock,
        journal=[],
    )


def probe_strict_purpose_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-purpose-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_purpose_draft_code(code: str) -> str:
    """Puts a strict purpose draft code in its canonical SPD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPD-"):
        return clean
    return f"SPD-{clean.replace(' ', '-')}"


def strict_purpose_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24722.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24722.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_purpose_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_scheduled_retention_groups_for_draft(items: list[ScheduledRetentionGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_strict_purpose_drafts_from_group(items: list[ScheduledRetentionGroup]) -> list[StrictPurposeDraft]:
    out: list[StrictPurposeDraft] = []
    for item in items:
        derived = new_strict_purpose_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_strict_purpose_draft(item: StrictPurposeDraft) -> str:
    return normalize_adaptive_retention_record_code(item.code)


def summarize_fallback_audit_cycles_for_draft(items: list[FallbackAuditCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_strict_purpose_drafts_from_cycle(items: list[FallbackAuditCycle]) -> list[StrictPurposeDraft]:
    out: list[StrictPurposeDraft] = []
    for item in items:
        derived = new_strict_purpose_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_strict_purpose_draft(item: StrictPurposeDraft) -> str:
    return normalize_fallback_audit_cycle_code(item.code)
