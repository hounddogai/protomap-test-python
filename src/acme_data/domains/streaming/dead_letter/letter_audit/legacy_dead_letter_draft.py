"""Legacy dead letter drafts: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.batch.dead_letter_batch import (
    DeadLetterBatch,
    classify_dead_letter_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyDeadLetterDraftStatus(StrEnum):
    """Where a legacy dead letter draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyDeadLetterDraft:
    """A legacy dead letter draft as the dead letter team keeps it."""

    code: str
    label: str
    ceiling: float
    updated_at: int
    expires_at: int
    model_id: str
    score: float
    window_days: int
    accuracy: float
    category: str
    sample_rate: float
    status: LegacyDeadLetterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeadLetterDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeadLetterDraftStatus) -> bool:
        match self.status:
            case LegacyDeadLetterDraftStatus.DRAFT:
                match next_:
                    case LegacyDeadLetterDraftStatus.CLOSED:
                        return True
                return False
            case LegacyDeadLetterDraftStatus.PENDING:
                match next_:
                    case LegacyDeadLetterDraftStatus.ACTIVE | LegacyDeadLetterDraftStatus.SUSPENDED:
                        return True
                return False
            case LegacyDeadLetterDraftStatus.ACTIVE:
                match next_:
                    case LegacyDeadLetterDraftStatus.CLOSED:
                        return True
                return False
            case LegacyDeadLetterDraftStatus.SUSPENDED:
                return next_ == LegacyDeadLetterDraftStatus.CLOSED
        return False

    def move_to(self, next_: LegacyDeadLetterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dead letter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.window_days) * float(self.updated_at), 2)

    def copy(self) -> LegacyDeadLetterDraft:
        return LegacyDeadLetterDraft(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            model_id=self.model_id,
            score=self.score,
            window_days=self.window_days,
            accuracy=self.accuracy,
            category=self.category,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_dead_letter_draft(code: str, label: str) -> LegacyDeadLetterDraft:
    """Starts a legacy dead letter draft in status draft."""
    return LegacyDeadLetterDraft(
        code=code,
        label=label,
        ceiling=0.0,
        updated_at=0,
        expires_at=0,
        model_id="",
        score=0.0,
        window_days=0,
        accuracy=0.0,
        category="",
        sample_rate=0.0,
        status=LegacyDeadLetterDraftStatus.DRAFT,
    )


class LegacyDeadLetterDraftRule(Protocol):
    """A rule a legacy dead letter draft must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeadLetterDraft) -> list[str]: ...


@dataclass
class LegacyDeadLetterDraftLabelLengthRule:
    max_length: int

    def check(self, item: LegacyDeadLetterDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeadLetterDraftModelIdLengthRule:
    max_length: int

    def check(self, item: LegacyDeadLetterDraft) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeadLetterDraftCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeadLetterDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeadLetterDraftValidator:
    """Runs every rule of a legacy dead letter draft."""

    rules: list[LegacyDeadLetterDraftRule]

    def validate(self, item: LegacyDeadLetterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeadLetterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeadLetterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dead_letter_draft_validator() -> LegacyDeadLetterDraftValidator:
    return LegacyDeadLetterDraftValidator(
        rules=[LegacyDeadLetterDraftLabelLengthRule(max_length=3600), LegacyDeadLetterDraftModelIdLengthRule(max_length=64), LegacyDeadLetterDraftCodePrefixRule(prefix="Q")],
    )


class LegacyDeadLetterDraftStore(Protocol):
    """Keeps legacy dead letter drafts by code."""

    def find(self, code: str) -> LegacyDeadLetterDraft | None: ...

    def save(self, item: LegacyDeadLetterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeadLetterDraft]: ...


@dataclass
class MemoryLegacyDeadLetterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeadLetterDraft]
    order: list[str]

    def find(self, code: str) -> LegacyDeadLetterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeadLetterDraft) -> None:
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

    def list(self) -> list[LegacyDeadLetterDraft]:
        out: list[LegacyDeadLetterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dead_letter_draft_store() -> LegacyDeadLetterDraftStore:
    return MemoryLegacyDeadLetterDraftStore(items={}, order=[])


@dataclass
class CachedLegacyDeadLetterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeadLetterDraftStore
    entries: dict[str, LegacyDeadLetterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeadLetterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeadLetterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeadLetterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeadLetterDraft]:
        return self.inner.list()


def new_cached_legacy_dead_letter_draft_store(
    inner: MemoryLegacyDeadLetterDraftStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeadLetterDraftStore:
    return CachedLegacyDeadLetterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeadLetterDraftQuery:
    """Selects legacy dead letter drafts. Empty fields match all."""

    category: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeadLetterDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeadLetterDraft]) -> list[LegacyDeadLetterDraft]:
        matched: list[LegacyDeadLetterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dead_letter_drafts(
    store: LegacyDeadLetterDraftStore,
    query: LegacyDeadLetterDraftQuery,
) -> list[LegacyDeadLetterDraft]:
    return query.apply(store.list())


@dataclass
class LegacyDeadLetterDraftView:
    """How screens and exports show a legacy dead letter draft."""

    code_text: str
    label_text: str
    ceiling: str
    updated_at: str
    expires_at_text: str
    model_id: str
    score: str
    window_days: str
    accuracy: str
    category: str
    sample_rate_text: str
    status_label: str


def to_legacy_dead_letter_draft_view(item: LegacyDeadLetterDraft) -> LegacyDeadLetterDraftView:
    return LegacyDeadLetterDraftView(
        code_text=truncate(item.code, 120),
        label_text=truncate(item.label, 64),
        ceiling=format(item.ceiling, ".2f"),
        updated_at=str(item.updated_at),
        expires_at_text=str(item.expires_at),
        model_id=truncate(item.model_id, 120),
        score=format(item.score, ".2f"),
        window_days=str(item.window_days),
        accuracy=format(item.accuracy, ".2f"),
        category=item.category,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dead_letter_draft_views(items: list[LegacyDeadLetterDraft]) -> list[LegacyDeadLetterDraftView]:
    views: list[LegacyDeadLetterDraftView] = []
    for item in items:
        views.append(to_legacy_dead_letter_draft_view(item))
    return views


def sum_legacy_dead_letter_draft_view(view: LegacyDeadLetterDraftView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_updated_at = int(view.updated_at)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_ceiling + float(parsed_updated_at) + float(parsed_expires_at)


@dataclass
class LegacyDeadLetterDraftService:
    """Moves legacy dead letter drafts through their life cycle and keeps a journal of what it did."""

    store: LegacyDeadLetterDraftStore
    validator: LegacyDeadLetterDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeadLetterDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeadLetterDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_dead_letter_draft_service(
    store: LegacyDeadLetterDraftStore,
    clock: Clock,
) -> LegacyDeadLetterDraftService:
    return LegacyDeadLetterDraftService(
        store=store,
        validator=default_legacy_dead_letter_draft_validator(),
        clock=clock,
        journal=[],
    )


def legacy_dead_letter_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def legacy_dead_letter_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_dead_letter_draft(score: float) -> str:
    """Names the band a legacy dead letter draft score falls in."""
    if score < 70.7:
        return "medium"
    if score < 77.9:
        return "low"
    if score < 97.3:
        return "ok"
    return "minimal"


def probe_legacy_dead_letter_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-dead-letter-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dead_letter_batches_for_draft(items: list[DeadLetterBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_legacy_dead_letter_drafts_from_batch(items: list[DeadLetterBatch]) -> list[LegacyDeadLetterDraft]:
    out: list[LegacyDeadLetterDraft] = []
    for item in items:
        derived = new_legacy_dead_letter_draft(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_legacy_dead_letter_draft(item: LegacyDeadLetterDraft) -> str:
    return classify_dead_letter_batch(item.net_total())
