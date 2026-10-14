"""Global consumer lag digests: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.draft.pending_consumer_lag_snapshot import PendingConsumerLagSnapshot
from acme_data.domains.streaming.consumer_lag.draft.scheduled_consumer_lag_allocation import (
    classify_scheduled_consumer_lag_allocation,
)
from acme_data.domains.streaming.dead_letter.adjustment.dead_letter_quota import (
    DeadLetterQuota,
    dead_letter_quota_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalConsumerLagDigestStatus(StrEnum):
    """Where a global consumer lag digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalConsumerLagDigest:
    """A global consumer lag digest as the consumer lag team keeps it."""

    code: str
    name: str
    pinned: bool
    expires_at: int
    window_days: int
    rate: float
    minimum: float
    status: GlobalConsumerLagDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConsumerLagDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalConsumerLagDigestStatus) -> bool:
        match self.status:
            case GlobalConsumerLagDigestStatus.PROPOSED:
                match next_:
                    case GlobalConsumerLagDigestStatus.APPROVED | GlobalConsumerLagDigestStatus.REJECTED:
                        return True
                return False
            case GlobalConsumerLagDigestStatus.APPROVED:
                return next_ == GlobalConsumerLagDigestStatus.REJECTED or next_ == GlobalConsumerLagDigestStatus.WITHDRAWN
            case GlobalConsumerLagDigestStatus.REJECTED:
                match next_:
                    case GlobalConsumerLagDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalConsumerLagDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global consumer lag digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_load(self) -> float:
        return round(self.rate + float(self.expires_at), 2)

    def copy(self) -> GlobalConsumerLagDigest:
        return GlobalConsumerLagDigest(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            expires_at=self.expires_at,
            window_days=self.window_days,
            rate=self.rate,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_consumer_lag_digest(code: str, name: str) -> GlobalConsumerLagDigest:
    """Starts a global consumer lag digest in status proposed."""
    return GlobalConsumerLagDigest(
        code=code,
        name=name,
        pinned=False,
        expires_at=0,
        window_days=0,
        rate=0.0,
        minimum=0.0,
        status=GlobalConsumerLagDigestStatus.PROPOSED,
    )


class GlobalConsumerLagDigestRule(Protocol):
    """A rule a global consumer lag digest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConsumerLagDigest) -> list[str]: ...


@dataclass
class GlobalConsumerLagDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class GlobalConsumerLagDigestRequiredCodeRule:
    message: str

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsumerLagDigestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalConsumerLagDigestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalConsumerLagDigestNameLengthRule:
    max_length: int

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalConsumerLagDigestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConsumerLagDigest) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalConsumerLagDigestValidator:
    """Runs every rule of a global consumer lag digest."""

    rules: list[GlobalConsumerLagDigestRule]

    def validate(self, item: GlobalConsumerLagDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalConsumerLagDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConsumerLagDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_consumer_lag_digest_validator() -> GlobalConsumerLagDigestValidator:
    return GlobalConsumerLagDigestValidator(
        rules=[GlobalConsumerLagDigestRateRangeRule(min=1.8, max=1104.6), GlobalConsumerLagDigestRequiredCodeRule(message="global consumer lag digest needs this field"), GlobalConsumerLagDigestWindowDaysRangeRule(min=16, max=64), GlobalConsumerLagDigestMinimumRangeRule(min=8.5, max=2504.3), GlobalConsumerLagDigestNameLengthRule(max_length=120), GlobalConsumerLagDigestExpiresAtRangeRule(min=120, max=3600)],
    )


class GlobalConsumerLagDigestStore(Protocol):
    """Keeps global consumer lag digests by code."""

    def find(self, code: str) -> GlobalConsumerLagDigest | None: ...

    def save(self, item: GlobalConsumerLagDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConsumerLagDigest]: ...


@dataclass
class MemoryGlobalConsumerLagDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConsumerLagDigest]
    order: list[str]

    def find(self, code: str) -> GlobalConsumerLagDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConsumerLagDigest) -> None:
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

    def list(self) -> list[GlobalConsumerLagDigest]:
        out: list[GlobalConsumerLagDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_consumer_lag_digest_store() -> GlobalConsumerLagDigestStore:
    return MemoryGlobalConsumerLagDigestStore(items={}, order=[])


@dataclass
class CachedGlobalConsumerLagDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConsumerLagDigestStore
    entries: dict[str, GlobalConsumerLagDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConsumerLagDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConsumerLagDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConsumerLagDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConsumerLagDigest]:
        return self.inner.list()


def new_cached_global_consumer_lag_digest_store(
    inner: MemoryGlobalConsumerLagDigestStore,
    ttl: int,
    clock: Clock,
) -> GlobalConsumerLagDigestStore:
    return CachedGlobalConsumerLagDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConsumerLagDigestQuery:
    """Selects global consumer lag digests. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConsumerLagDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConsumerLagDigest]) -> list[GlobalConsumerLagDigest]:
        matched: list[GlobalConsumerLagDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_consumer_lag_digests(
    store: GlobalConsumerLagDigestStore,
    query: GlobalConsumerLagDigestQuery,
) -> list[GlobalConsumerLagDigest]:
    return query.apply(store.list())


@dataclass
class GlobalConsumerLagDigestDesk:
    """Moves global consumer lag digests through their life cycle and keeps a journal of what it did."""

    store: GlobalConsumerLagDigestStore
    validator: GlobalConsumerLagDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consumer lag digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalConsumerLagDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global consumer lag digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalConsumerLagDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_global_consumer_lag_digest_desk(
    store: GlobalConsumerLagDigestStore,
    clock: Clock,
) -> GlobalConsumerLagDigestDesk:
    return GlobalConsumerLagDigestDesk(
        store=store,
        validator=default_global_consumer_lag_digest_validator(),
        clock=clock,
        journal=[],
    )


def global_consumer_lag_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def global_consumer_lag_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_global_consumer_lag_digest(score: float) -> str:
    """Names the band a global consumer lag digest score falls in."""
    if score < 18.6:
        return "elevated"
    if score < 47.3:
        return "high"
    if score < 75.7:
        return "minimal"
    return "watch"


def summarize_pending_consumer_lag_snapshots_for_digest(
    items: list[PendingConsumerLagSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_global_consumer_lag_digests_from_snapshot(
    items: list[PendingConsumerLagSnapshot],
) -> list[GlobalConsumerLagDigest]:
    out: list[GlobalConsumerLagDigest] = []
    for item in items:
        derived = new_global_consumer_lag_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_global_consumer_lag_digest(item: GlobalConsumerLagDigest) -> str:
    return classify_scheduled_consumer_lag_allocation(item.effective_load())


def summarize_dead_letter_quotas_for_digest(items: list[DeadLetterQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_global_consumer_lag_digests_from_quota(items: list[DeadLetterQuota]) -> list[GlobalConsumerLagDigest]:
    out: list[GlobalConsumerLagDigest] = []
    for item in items:
        derived = new_global_consumer_lag_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_global_consumer_lag_digest(item: GlobalConsumerLagDigest) -> float:
    return dead_letter_quota_weight(9, True)
