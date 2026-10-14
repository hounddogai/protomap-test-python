"""Pending audit profiles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingAuditProfileStatus(StrEnum):
    """Where a pending audit profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingAuditProfile:
    """A pending audit profile as the audit team keeps it."""

    code: str
    title: str
    summary: str
    weight: float
    dataset_id: str
    row_count: int
    ratio: float
    budget: float
    quantity: int
    description: str
    attributes: dict[str, str]
    status: PendingAuditProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAuditProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingAuditProfileStatus) -> bool:
        match self.status:
            case PendingAuditProfileStatus.IDLE:
                match next_:
                    case PendingAuditProfileStatus.WARMING | PendingAuditProfileStatus.STOPPED:
                        return True
                return False
            case PendingAuditProfileStatus.WARMING:
                match next_:
                    case PendingAuditProfileStatus.READY | PendingAuditProfileStatus.DRAINING:
                        return True
                return False
            case PendingAuditProfileStatus.READY:
                return next_ == PendingAuditProfileStatus.STOPPED
            case PendingAuditProfileStatus.DRAINING:
                return next_ == PendingAuditProfileStatus.STOPPED
        return False

    def move_to(self, next_: PendingAuditProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending audit profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.row_count) + self.ratio, 2)

    def copy(self) -> PendingAuditProfile:
        return PendingAuditProfile(
            code=self.code,
            title=self.title,
            summary=self.summary,
            weight=self.weight,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            ratio=self.ratio,
            budget=self.budget,
            quantity=self.quantity,
            description=self.description,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_audit_profile(code: str, title: str) -> PendingAuditProfile:
    """Starts a pending audit profile in status idle."""
    return PendingAuditProfile(
        code=code,
        title=title,
        summary="",
        weight=0.0,
        dataset_id="",
        row_count=0,
        ratio=0.0,
        budget=0.0,
        quantity=0,
        description="",
        attributes={},
        status=PendingAuditProfileStatus.IDLE,
    )


class PendingAuditProfileRule(Protocol):
    """A rule a pending audit profile must pass. Check returns its problems, or none."""

    def check(self, item: PendingAuditProfile) -> list[str]: ...


@dataclass
class PendingAuditProfileRequiredCodeRule:
    message: str

    def check(self, item: PendingAuditProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAuditProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingAuditProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAuditProfileTitleLengthRule:
    max_length: int

    def check(self, item: PendingAuditProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAuditProfileValidator:
    """Runs every rule of a pending audit profile."""

    rules: list[PendingAuditProfileRule]

    def validate(self, item: PendingAuditProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAuditProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAuditProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_audit_profile_validator() -> PendingAuditProfileValidator:
    return PendingAuditProfileValidator(
        rules=[PendingAuditProfileRequiredCodeRule(message="pending audit profile needs an entry"), PendingAuditProfileRowCountRangeRule(min=32, max=86400), PendingAuditProfileTitleLengthRule(max_length=64)],
    )


class PendingAuditProfileStore(Protocol):
    """Keeps pending audit profiles by code."""

    def find(self, code: str) -> PendingAuditProfile | None: ...

    def save(self, item: PendingAuditProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAuditProfile]: ...


@dataclass
class MemoryPendingAuditProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAuditProfile]
    order: list[str]

    def find(self, code: str) -> PendingAuditProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAuditProfile) -> None:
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

    def list(self) -> list[PendingAuditProfile]:
        out: list[PendingAuditProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_audit_profile_store() -> PendingAuditProfileStore:
    return MemoryPendingAuditProfileStore(items={}, order=[])


@dataclass
class CachedPendingAuditProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAuditProfileStore
    entries: dict[str, PendingAuditProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAuditProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAuditProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAuditProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAuditProfile]:
        return self.inner.list()


def new_cached_pending_audit_profile_store(
    inner: MemoryPendingAuditProfileStore,
    ttl: int,
    clock: Clock,
) -> PendingAuditProfileStore:
    return CachedPendingAuditProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAuditProfileQuery:
    """Selects pending audit profiles. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAuditProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAuditProfile]) -> list[PendingAuditProfile]:
        matched: list[PendingAuditProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_audit_profiles(
    store: PendingAuditProfileStore,
    query: PendingAuditProfileQuery,
) -> list[PendingAuditProfile]:
    return query.apply(store.list())


@dataclass
class PendingAuditProfileView:
    """How screens and exports show a pending audit profile."""

    code: str
    title: str
    summary: str
    weight_text: str
    dataset_id: str
    row_count: str
    ratio: str
    budget: str
    quantity_text: str
    description: str
    status_label: str


def to_pending_audit_profile_view(item: PendingAuditProfile) -> PendingAuditProfileView:
    return PendingAuditProfileView(
        code=item.code,
        title=item.title,
        summary=item.summary,
        weight_text=format(item.weight, ".2f"),
        dataset_id=item.dataset_id,
        row_count=str(item.row_count),
        ratio=format(item.ratio, ".2f"),
        budget=format(item.budget, ".2f"),
        quantity_text=str(item.quantity),
        description=truncate(item.description, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_audit_profile_views(items: list[PendingAuditProfile]) -> list[PendingAuditProfileView]:
    views: list[PendingAuditProfileView] = []
    for item in items:
        views.append(to_pending_audit_profile_view(item))
    return views


def sum_pending_audit_profile_view(view: PendingAuditProfileView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_row_count = int(view.row_count)
    parsed_ratio = float(view.ratio)
    return parsed_weight + float(parsed_row_count) + parsed_ratio


@dataclass
class PendingAuditProfileDesk:
    """Moves pending audit profiles through their life cycle and keeps a journal of what it did."""

    store: PendingAuditProfileStore
    validator: PendingAuditProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending audit profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAuditProfileStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending audit profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAuditProfileStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_pending_audit_profile_desk(store: PendingAuditProfileStore, clock: Clock) -> PendingAuditProfileDesk:
    return PendingAuditProfileDesk(
        store=store,
        validator=default_pending_audit_profile_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_audit_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-audit-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_audit_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_audit_profile(score: float) -> str:
    """Names the band a pending audit profile score falls in."""
    if score < 20.0:
        return "ok"
    if score < 54.4:
        return "watch"
    if score < 56.4:
        return "low"
    return "elevated"
