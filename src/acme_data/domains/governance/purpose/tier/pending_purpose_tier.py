"""Pending purpose tiers: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.milestone.capped_consent_slot import CappedConsentSlot
from acme_data.domains.governance.consent.milestone.consent_review import consent_review_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingPurposeTierStatus(StrEnum):
    """Where a pending purpose tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingPurposeTier:
    """The record of a pending purpose tier and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    feature_name: str
    drift: float
    row_count: int
    watermark: int
    source: str
    updated_at: int
    status: PendingPurposeTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPurposeTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingPurposeTierStatus) -> bool:
        match self.status:
            case PendingPurposeTierStatus.IDLE:
                match next_:
                    case PendingPurposeTierStatus.WARMING:
                        return True
                return False
            case PendingPurposeTierStatus.WARMING:
                match next_:
                    case PendingPurposeTierStatus.READY:
                        return True
                return False
            case PendingPurposeTierStatus.READY:
                return next_ == PendingPurposeTierStatus.DRAINING or next_ == PendingPurposeTierStatus.STOPPED
            case PendingPurposeTierStatus.DRAINING:
                match next_:
                    case PendingPurposeTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingPurposeTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending purpose tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'pending purpose tier'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.drift - float(self.row_count), 2)

    def copy(self) -> PendingPurposeTier:
        return PendingPurposeTier(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            feature_name=self.feature_name,
            drift=self.drift,
            row_count=self.row_count,
            watermark=self.watermark,
            source=self.source,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_purpose_tier(code: str, name: str) -> PendingPurposeTier:
    """Starts a pending purpose tier in status idle."""
    return PendingPurposeTier(
        code=code,
        name=name,
        attributes={},
        feature_name="",
        drift=0.0,
        row_count=0,
        watermark=0,
        source="",
        updated_at=0,
        status=PendingPurposeTierStatus.IDLE,
    )


class PendingPurposeTierRule(Protocol):
    """A rule a pending purpose tier must pass. Check returns its problems, or none."""

    def check(self, item: PendingPurposeTier) -> list[str]: ...


@dataclass
class PendingPurposeTierUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingPurposeTier) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingPurposeTierWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PendingPurposeTier) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingPurposeTierCodePrefixRule:
    prefix: str

    def check(self, item: PendingPurposeTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingPurposeTierRequiredSourceRule:
    message: str

    def check(self, item: PendingPurposeTier) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposeTierValidator:
    """Runs every rule of a pending purpose tier."""

    rules: list[PendingPurposeTierRule]

    def validate(self, item: PendingPurposeTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingPurposeTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPurposeTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_purpose_tier_validator() -> PendingPurposeTierValidator:
    return PendingPurposeTierValidator(
        rules=[PendingPurposeTierUpdatedAtRangeRule(min=16, max=255), PendingPurposeTierWatermarkRangeRule(min=120, max=86400), PendingPurposeTierCodePrefixRule(prefix="Q"), PendingPurposeTierRequiredSourceRule(message="pending purpose tier needs a value")],
    )


class PendingPurposeTierStore(Protocol):
    """Keeps pending purpose tiers by code."""

    def find(self, code: str) -> PendingPurposeTier | None: ...

    def save(self, item: PendingPurposeTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPurposeTier]: ...


@dataclass
class MemoryPendingPurposeTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPurposeTier]
    order: list[str]

    def find(self, code: str) -> PendingPurposeTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPurposeTier) -> None:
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

    def list(self) -> list[PendingPurposeTier]:
        out: list[PendingPurposeTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_purpose_tier_store() -> PendingPurposeTierStore:
    return MemoryPendingPurposeTierStore(items={}, order=[])


@dataclass
class CachedPendingPurposeTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPurposeTierStore
    entries: dict[str, PendingPurposeTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPurposeTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPurposeTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPurposeTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPurposeTier]:
        return self.inner.list()


def new_cached_pending_purpose_tier_store(
    inner: MemoryPendingPurposeTierStore,
    ttl: int,
    clock: Clock,
) -> PendingPurposeTierStore:
    return CachedPendingPurposeTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPurposeTierQuery:
    """Selects pending purpose tiers. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPurposeTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPurposeTier]) -> list[PendingPurposeTier]:
        matched: list[PendingPurposeTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_purpose_tiers(
    store: PendingPurposeTierStore,
    query: PendingPurposeTierQuery,
) -> list[PendingPurposeTier]:
    return query.apply(store.list())


@dataclass
class PendingPurposeTierView:
    """How screens and exports show a pending purpose tier."""

    code: str
    name: str
    feature_name: str
    drift: str
    row_count: str
    watermark: str
    source: str
    updated_at: str
    status_label: str


def to_pending_purpose_tier_view(item: PendingPurposeTier) -> PendingPurposeTierView:
    return PendingPurposeTierView(
        code=item.code,
        name=item.name,
        feature_name=truncate(item.feature_name, 64),
        drift=format(item.drift, ".2f"),
        row_count=str(item.row_count),
        watermark=str(item.watermark),
        source=item.source,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_purpose_tier_views(items: list[PendingPurposeTier]) -> list[PendingPurposeTierView]:
    views: list[PendingPurposeTierView] = []
    for item in items:
        views.append(to_pending_purpose_tier_view(item))
    return views


def sum_pending_purpose_tier_view(view: PendingPurposeTierView) -> float:
    parsed_drift = float(view.drift)
    parsed_row_count = int(view.row_count)
    parsed_watermark = int(view.watermark)
    return parsed_drift + float(parsed_row_count) + float(parsed_watermark)


@dataclass
class PendingPurposeTierWorkflow:
    """Moves pending purpose tiers through their life cycle and keeps a journal of what it did."""

    store: PendingPurposeTierStore
    validator: PendingPurposeTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPurposeTierStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPurposeTierStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_pending_purpose_tier_workflow(store: PendingPurposeTierStore, clock: Clock) -> PendingPurposeTierWorkflow:
    return PendingPurposeTierWorkflow(
        store=store,
        validator=default_pending_purpose_tier_validator(),
        clock=clock,
        journal=[],
    )


def pending_purpose_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_pending_purpose_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-purpose-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_purpose_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48273.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48273.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_purpose_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_consent_slots_for_tier(items: list[CappedConsentSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_purpose_tiers_from_slot(items: list[CappedConsentSlot]) -> list[PendingPurposeTier]:
    out: list[PendingPurposeTier] = []
    for item in items:
        derived = new_pending_purpose_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_pending_purpose_tier(item: PendingPurposeTier) -> str:
    return consent_review_bucket(item.adjusted_load())
