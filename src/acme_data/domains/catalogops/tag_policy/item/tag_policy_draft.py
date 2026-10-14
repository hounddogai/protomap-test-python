"""Tag policy drafts: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.review.default_steward_review import classify_default_steward_review
from acme_data.domains.catalogops.steward.review.steward_metric import StewardMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class TagPolicyDraftStatus(StrEnum):
    """Where a tag policy draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TagPolicyDraft:
    """The record of a tag policy draft and its current status."""

    code: str
    label: str
    contact_email: str
    attempts: int
    approved: bool
    status: TagPolicyDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyDraftStatus) -> bool:
        match self.status:
            case TagPolicyDraftStatus.REQUESTED:
                return next_ == TagPolicyDraftStatus.REVOKED
            case TagPolicyDraftStatus.GRANTED:
                match next_:
                    case TagPolicyDraftStatus.EXPIRED:
                        return True
                return False
            case TagPolicyDraftStatus.REVOKED:
                return next_ == TagPolicyDraftStatus.EXPIRED
        return False

    def move_to(self, next_: TagPolicyDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> TagPolicyDraft:
        return TagPolicyDraft(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            attempts=self.attempts,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_draft(code: str, label: str) -> TagPolicyDraft:
    """Starts a tag policy draft in status requested."""
    return TagPolicyDraft(
        code=code,
        label=label,
        contact_email="",
        attempts=0,
        approved=False,
        status=TagPolicyDraftStatus.REQUESTED,
    )


class TagPolicyDraftRule(Protocol):
    """A rule a tag policy draft must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyDraft) -> list[str]: ...


@dataclass
class TagPolicyDraftRequiredLabelRule:
    message: str

    def check(self, item: TagPolicyDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyDraftAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: TagPolicyDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class TagPolicyDraftApprovedGuardRule:
    limit: int

    def check(self, item: TagPolicyDraft) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class TagPolicyDraftContactEmailLengthRule:
    max_length: int

    def check(self, item: TagPolicyDraft) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyDraftAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyDraft) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyDraftLabelLengthRule:
    max_length: int

    def check(self, item: TagPolicyDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyDraftValidator:
    """Runs every rule of a tag policy draft."""

    rules: list[TagPolicyDraftRule]

    def validate(self, item: TagPolicyDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_draft_validator() -> TagPolicyDraftValidator:
    return TagPolicyDraftValidator(
        rules=[TagPolicyDraftRequiredLabelRule(message="tag policy draft needs an entry"), TagPolicyDraftAllowedContactEmailRule(allowed=["adaptive"]), TagPolicyDraftApprovedGuardRule(limit=86400), TagPolicyDraftContactEmailLengthRule(max_length=255), TagPolicyDraftAttemptsRangeRule(min=80, max=86400), TagPolicyDraftLabelLengthRule(max_length=64)],
    )


class TagPolicyDraftStore(Protocol):
    """Keeps tag policy drafts by code."""

    def find(self, code: str) -> TagPolicyDraft | None: ...

    def save(self, item: TagPolicyDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyDraft]: ...


@dataclass
class MemoryTagPolicyDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyDraft]
    order: list[str]

    def find(self, code: str) -> TagPolicyDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyDraft) -> None:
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

    def list(self) -> list[TagPolicyDraft]:
        out: list[TagPolicyDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_draft_store() -> TagPolicyDraftStore:
    return MemoryTagPolicyDraftStore(items={}, order=[])


@dataclass
class CachedTagPolicyDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyDraftStore
    entries: dict[str, TagPolicyDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyDraft]:
        return self.inner.list()


def new_cached_tag_policy_draft_store(
    inner: MemoryTagPolicyDraftStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyDraftStore:
    return CachedTagPolicyDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyDraftQuery:
    """Selects tag policy drafts. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyDraft]) -> list[TagPolicyDraft]:
        matched: list[TagPolicyDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_drafts(store: TagPolicyDraftStore, query: TagPolicyDraftQuery) -> list[TagPolicyDraft]:
    return query.apply(store.list())


@dataclass
class TagPolicyDraftView:
    """How screens and exports show a tag policy draft."""

    code: str
    label: str
    contact_email: str
    attempts: str
    approved: str
    status_label: str


def to_tag_policy_draft_view(item: TagPolicyDraft) -> TagPolicyDraftView:
    return TagPolicyDraftView(
        code=item.code,
        label=truncate(item.label, 80),
        contact_email=item.contact_email,
        attempts=str(item.attempts),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_draft_views(items: list[TagPolicyDraft]) -> list[TagPolicyDraftView]:
    views: list[TagPolicyDraftView] = []
    for item in items:
        views.append(to_tag_policy_draft_view(item))
    return views


def sum_tag_policy_draft_view(view: TagPolicyDraftView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class TagPolicyDraftService:
    """Moves tag policy drafts through their life cycle and keeps a journal of what it did."""

    store: TagPolicyDraftStore
    validator: TagPolicyDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyDraftStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyDraftStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_tag_policy_draft_service(store: TagPolicyDraftStore, clock: Clock) -> TagPolicyDraftService:
    return TagPolicyDraftService(
        store=store,
        validator=default_tag_policy_draft_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def tag_policy_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57898.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57898.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_steward_metrics_for_draft(items: list[StewardMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_tag_policy_drafts_from_metric(items: list[StewardMetric]) -> list[TagPolicyDraft]:
    out: list[TagPolicyDraft] = []
    for item in items:
        derived = new_tag_policy_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_tag_policy_draft(item: TagPolicyDraft) -> str:
    return classify_default_steward_review(item.measured_value())
