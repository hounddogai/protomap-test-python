"""Capped tag policy checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.request.legacy_certification_digest import LegacyCertificationDigest
from acme_data.domains.catalogops.certification.request.scheduled_certification_request import (
    normalize_scheduled_certification_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedTagPolicyCheckpointStatus(StrEnum):
    """Where a capped tag policy checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedTagPolicyCheckpoint:
    """The record of a capped tag policy checkpoint and its current status."""

    code: str
    title: str
    weight: float
    pinned: bool
    expires_at: int
    bytes_scanned: int
    maximum: float
    phone: str
    limit: int
    null_ratio: float
    status: CappedTagPolicyCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTagPolicyCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedTagPolicyCheckpointStatus) -> bool:
        match self.status:
            case CappedTagPolicyCheckpointStatus.PLANNED:
                return next_ == CappedTagPolicyCheckpointStatus.IN_PROGRESS
            case CappedTagPolicyCheckpointStatus.SCHEDULED:
                match next_:
                    case CappedTagPolicyCheckpointStatus.IN_PROGRESS:
                        return True
                return False
            case CappedTagPolicyCheckpointStatus.IN_PROGRESS:
                match next_:
                    case CappedTagPolicyCheckpointStatus.CANCELLED:
                        return True
                return False
            case CappedTagPolicyCheckpointStatus.COMPLETED:
                return next_ == CappedTagPolicyCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: CappedTagPolicyCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped tag policy checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'capped tag policy checkpoint'} {self.code}"

    def effective_value(self) -> float:
        return round(self.maximum + self.null_ratio, 2)

    def copy(self) -> CappedTagPolicyCheckpoint:
        return CappedTagPolicyCheckpoint(
            code=self.code,
            title=self.title,
            weight=self.weight,
            pinned=self.pinned,
            expires_at=self.expires_at,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            phone=self.phone,
            limit=self.limit,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_tag_policy_checkpoint(code: str, title: str) -> CappedTagPolicyCheckpoint:
    """Starts a capped tag policy checkpoint in status planned."""
    return CappedTagPolicyCheckpoint(
        code=code,
        title=title,
        weight=0.0,
        pinned=False,
        expires_at=0,
        bytes_scanned=0,
        maximum=0.0,
        phone="",
        limit=0,
        null_ratio=0.0,
        status=CappedTagPolicyCheckpointStatus.PLANNED,
    )


class CappedTagPolicyCheckpointRule(Protocol):
    """A rule a capped tag policy checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]: ...


@dataclass
class CappedTagPolicyCheckpointPinnedGuardRule:
    limit: float

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        if item.pinned and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CappedTagPolicyCheckpointAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is expired"]
        return []


@dataclass
class CappedTagPolicyCheckpointMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTagPolicyCheckpointRequiredTitleRule:
    message: str

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTagPolicyCheckpointWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CappedTagPolicyCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTagPolicyCheckpointValidator:
    """Runs every rule of a capped tag policy checkpoint."""

    rules: list[CappedTagPolicyCheckpointRule]

    def validate(self, item: CappedTagPolicyCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTagPolicyCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTagPolicyCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_tag_policy_checkpoint_validator() -> CappedTagPolicyCheckpointValidator:
    return CappedTagPolicyCheckpointValidator(
        rules=[CappedTagPolicyCheckpointPinnedGuardRule(limit=2.3), CappedTagPolicyCheckpointAllowedPhoneRule(allowed=["pending"]), CappedTagPolicyCheckpointMaximumRangeRule(min=3.8, max=2660.7), CappedTagPolicyCheckpointRequiredTitleRule(message="capped tag policy checkpoint needs this field"), CappedTagPolicyCheckpointWeightRangeRule(min=7.3, max=106.2), CappedTagPolicyCheckpointRequiredCodeRule(message="capped tag policy checkpoint needs a value")],
    )


class CappedTagPolicyCheckpointStore(Protocol):
    """Keeps capped tag policy checkpoints by code."""

    def find(self, code: str) -> CappedTagPolicyCheckpoint | None: ...

    def save(self, item: CappedTagPolicyCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTagPolicyCheckpoint]: ...


@dataclass
class MemoryCappedTagPolicyCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTagPolicyCheckpoint]
    order: list[str]

    def find(self, code: str) -> CappedTagPolicyCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTagPolicyCheckpoint) -> None:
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

    def list(self) -> list[CappedTagPolicyCheckpoint]:
        out: list[CappedTagPolicyCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_tag_policy_checkpoint_store() -> CappedTagPolicyCheckpointStore:
    return MemoryCappedTagPolicyCheckpointStore(items={}, order=[])


@dataclass
class CachedCappedTagPolicyCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTagPolicyCheckpointStore
    entries: dict[str, CappedTagPolicyCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTagPolicyCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTagPolicyCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTagPolicyCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTagPolicyCheckpoint]:
        return self.inner.list()


def new_cached_capped_tag_policy_checkpoint_store(
    inner: MemoryCappedTagPolicyCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CappedTagPolicyCheckpointStore:
    return CachedCappedTagPolicyCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTagPolicyCheckpointQuery:
    """Selects capped tag policy checkpoints. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTagPolicyCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTagPolicyCheckpoint]) -> list[CappedTagPolicyCheckpoint]:
        matched: list[CappedTagPolicyCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_tag_policy_checkpoints(
    store: CappedTagPolicyCheckpointStore,
    query: CappedTagPolicyCheckpointQuery,
) -> list[CappedTagPolicyCheckpoint]:
    return query.apply(store.list())


@dataclass
class CappedTagPolicyCheckpointReport:
    """Totals of capped tag policy checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_capped_tag_policy_checkpoint_report(
    title: str,
    items: list[CappedTagPolicyCheckpoint],
    clock: Clock,
) -> CappedTagPolicyCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedTagPolicyCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedTagPolicyCheckpointService:
    """Moves capped tag policy checkpoints through their life cycle and keeps a journal of what it did."""

    store: CappedTagPolicyCheckpointStore
    validator: CappedTagPolicyCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped tag policy checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedTagPolicyCheckpointStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped tag policy checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedTagPolicyCheckpointStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_tag_policy_checkpoint_service(
    store: CappedTagPolicyCheckpointStore,
    clock: Clock,
) -> CappedTagPolicyCheckpointService:
    return CappedTagPolicyCheckpointService(
        store=store,
        validator=default_capped_tag_policy_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def capped_tag_policy_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_tag_policy_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_tag_policy_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-tag-policy-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_certification_digests_for_checkpoint(
    items: list[LegacyCertificationDigest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_capped_tag_policy_checkpoints_from_digest(
    items: list[LegacyCertificationDigest],
) -> list[CappedTagPolicyCheckpoint]:
    out: list[CappedTagPolicyCheckpoint] = []
    for item in items:
        derived = new_capped_tag_policy_checkpoint(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_capped_tag_policy_checkpoint(item: CappedTagPolicyCheckpoint) -> str:
    return normalize_scheduled_certification_request_code(item.code)
