"""Legacy quarantine profiles: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.manifests.batched_quarantine_claim import (
    normalize_batched_quarantine_claim_code,
)
from acme_data.domains.quality.quarantine.manifests.quarantine_review import QuarantineReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyQuarantineProfileStatus(StrEnum):
    """Where a legacy quarantine profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyQuarantineProfile:
    """One legacy quarantine profile, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    quantity: int
    model_id: str
    phone: str
    ends_at: int
    name: str
    drift: float
    segment: str
    channel: str
    status: LegacyQuarantineProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQuarantineProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyQuarantineProfileStatus) -> bool:
        match self.status:
            case LegacyQuarantineProfileStatus.CREATED:
                match next_:
                    case LegacyQuarantineProfileStatus.VALIDATED | LegacyQuarantineProfileStatus.PUBLISHED:
                        return True
                return False
            case LegacyQuarantineProfileStatus.VALIDATED:
                match next_:
                    case LegacyQuarantineProfileStatus.PUBLISHED | LegacyQuarantineProfileStatus.RETIRED:
                        return True
                return False
            case LegacyQuarantineProfileStatus.PUBLISHED:
                match next_:
                    case LegacyQuarantineProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQuarantineProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy quarantine profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.ends_at) * self.drift, 2)

    def copy(self) -> LegacyQuarantineProfile:
        return LegacyQuarantineProfile(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            quantity=self.quantity,
            model_id=self.model_id,
            phone=self.phone,
            ends_at=self.ends_at,
            name=self.name,
            drift=self.drift,
            segment=self.segment,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_quarantine_profile(code: str, label: str) -> LegacyQuarantineProfile:
    """Starts a legacy quarantine profile in status created."""
    return LegacyQuarantineProfile(
        code=code,
        label=label,
        row_count=0,
        quantity=0,
        model_id="",
        phone="",
        ends_at=0,
        name="",
        drift=0.0,
        segment="",
        channel="",
        status=LegacyQuarantineProfileStatus.CREATED,
    )


class LegacyQuarantineProfileRule(Protocol):
    """A rule a legacy quarantine profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQuarantineProfile) -> list[str]: ...


@dataclass
class LegacyQuarantineProfileLabelLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQuarantineProfile) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyQuarantineProfileModelIdLengthRule:
    max_length: int

    def check(self, item: LegacyQuarantineProfile) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQuarantineProfileQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQuarantineProfile) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyQuarantineProfileRequiredPhoneRule:
    message: str

    def check(self, item: LegacyQuarantineProfile) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQuarantineProfileValidator:
    """Runs every rule of a legacy quarantine profile."""

    rules: list[LegacyQuarantineProfileRule]

    def validate(self, item: LegacyQuarantineProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQuarantineProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQuarantineProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_quarantine_profile_validator() -> LegacyQuarantineProfileValidator:
    return LegacyQuarantineProfileValidator(
        rules=[LegacyQuarantineProfileLabelLengthRule(max_length=120), LegacyQuarantineProfileRowCountRangeRule(min=32, max=120), LegacyQuarantineProfileModelIdLengthRule(max_length=120), LegacyQuarantineProfileQuantityRangeRule(min=32, max=86400), LegacyQuarantineProfileRequiredPhoneRule(message="legacy quarantine profile needs this field")],
    )


class LegacyQuarantineProfileStore(Protocol):
    """Keeps legacy quarantine profiles by code."""

    def find(self, code: str) -> LegacyQuarantineProfile | None: ...

    def save(self, item: LegacyQuarantineProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQuarantineProfile]: ...


@dataclass
class MemoryLegacyQuarantineProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQuarantineProfile]
    order: list[str]

    def find(self, code: str) -> LegacyQuarantineProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQuarantineProfile) -> None:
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

    def list(self) -> list[LegacyQuarantineProfile]:
        out: list[LegacyQuarantineProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_quarantine_profile_store() -> LegacyQuarantineProfileStore:
    return MemoryLegacyQuarantineProfileStore(items={}, order=[])


@dataclass
class CachedLegacyQuarantineProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQuarantineProfileStore
    entries: dict[str, LegacyQuarantineProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQuarantineProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQuarantineProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQuarantineProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQuarantineProfile]:
        return self.inner.list()


def new_cached_legacy_quarantine_profile_store(
    inner: MemoryLegacyQuarantineProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyQuarantineProfileStore:
    return CachedLegacyQuarantineProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQuarantineProfileQuery:
    """Selects legacy quarantine profiles. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQuarantineProfile) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQuarantineProfile]) -> list[LegacyQuarantineProfile]:
        matched: list[LegacyQuarantineProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_quarantine_profiles(
    store: LegacyQuarantineProfileStore,
    query: LegacyQuarantineProfileQuery,
) -> list[LegacyQuarantineProfile]:
    return query.apply(store.list())


@dataclass
class LegacyQuarantineProfileView:
    """How screens and exports show a legacy quarantine profile."""

    code: str
    label_text: str
    row_count: str
    quantity: str
    model_id: str
    phone: str
    ends_at: str
    name: str
    drift_text: str
    segment_text: str
    channel: str
    status_label: str


def to_legacy_quarantine_profile_view(item: LegacyQuarantineProfile) -> LegacyQuarantineProfileView:
    return LegacyQuarantineProfileView(
        code=item.code,
        label_text=truncate(item.label, 64),
        row_count=str(item.row_count),
        quantity=str(item.quantity),
        model_id=item.model_id,
        phone=item.phone,
        ends_at=str(item.ends_at),
        name=item.name,
        drift_text=format(item.drift, ".2f"),
        segment_text=item.segment,
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_quarantine_profile_views(items: list[LegacyQuarantineProfile]) -> list[LegacyQuarantineProfileView]:
    views: list[LegacyQuarantineProfileView] = []
    for item in items:
        views.append(to_legacy_quarantine_profile_view(item))
    return views


def sum_legacy_quarantine_profile_view(view: LegacyQuarantineProfileView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_quantity = int(view.quantity)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_row_count) + float(parsed_quantity) + float(parsed_ends_at)


@dataclass
class LegacyQuarantineProfileDesk:
    """Moves legacy quarantine profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyQuarantineProfileStore
    validator: LegacyQuarantineProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQuarantineProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy quarantine profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQuarantineProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_quarantine_profile_desk(
    store: LegacyQuarantineProfileStore,
    clock: Clock,
) -> LegacyQuarantineProfileDesk:
    return LegacyQuarantineProfileDesk(
        store=store,
        validator=default_legacy_quarantine_profile_validator(),
        clock=clock,
        journal=[],
    )


def legacy_quarantine_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_quarantine_profile_code(code: str) -> str:
    """Puts a legacy quarantine profile code in its canonical LQP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQP-"):
        return clean
    return f"LQP-{clean.replace(' ', '-')}"


def summarize_quarantine_reviews_for_profile(items: list[QuarantineReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_legacy_quarantine_profiles_from_review(items: list[QuarantineReview]) -> list[LegacyQuarantineProfile]:
    out: list[LegacyQuarantineProfile] = []
    for item in items:
        derived = new_legacy_quarantine_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_legacy_quarantine_profile(item: LegacyQuarantineProfile) -> str:
    return normalize_batched_quarantine_claim_code(item.code)
