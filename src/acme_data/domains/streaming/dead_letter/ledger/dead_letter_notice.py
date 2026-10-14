"""Dead letter notices: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_manifest.rolling_consumer_lag_proposal import (
    RollingConsumerLagProposal,
)
from acme_data.domains.streaming.consumer_lag.lag_manifest.seasonal_consumer_lag_manifest import (
    classify_seasonal_consumer_lag_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterNoticeStatus(StrEnum):
    """Where a dead letter notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterNotice:
    """A dead letter notice as the dead letter team keeps it."""

    code: str
    title: str
    unit: str
    sequence: int
    phone: str
    currency: str
    accuracy: float
    model_id: str
    status: DeadLetterNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterNoticeStatus) -> bool:
        match self.status:
            case DeadLetterNoticeStatus.IDLE:
                return next_ == DeadLetterNoticeStatus.WARMING
            case DeadLetterNoticeStatus.WARMING:
                match next_:
                    case DeadLetterNoticeStatus.READY | DeadLetterNoticeStatus.DRAINING:
                        return True
                return False
            case DeadLetterNoticeStatus.READY:
                return next_ == DeadLetterNoticeStatus.DRAINING or next_ == DeadLetterNoticeStatus.STOPPED
            case DeadLetterNoticeStatus.DRAINING:
                return next_ == DeadLetterNoticeStatus.STOPPED
        return False

    def move_to(self, next_: DeadLetterNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.accuracy * float(self.sequence), 2)

    def copy(self) -> DeadLetterNotice:
        return DeadLetterNotice(
            code=self.code,
            title=self.title,
            unit=self.unit,
            sequence=self.sequence,
            phone=self.phone,
            currency=self.currency,
            accuracy=self.accuracy,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_dead_letter_notice(code: str, title: str) -> DeadLetterNotice:
    """Starts a dead letter notice in status idle."""
    return DeadLetterNotice(
        code=code,
        title=title,
        unit="",
        sequence=0,
        phone="",
        currency="",
        accuracy=0.0,
        model_id="",
        status=DeadLetterNoticeStatus.IDLE,
    )


class DeadLetterNoticeRule(Protocol):
    """A rule a dead letter notice must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterNotice) -> list[str]: ...


@dataclass
class DeadLetterNoticeRequiredUnitRule:
    message: str

    def check(self, item: DeadLetterNotice) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterNoticeRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterNoticeAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterNotice) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterNoticeCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterNoticeSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterNotice) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterNoticeValidator:
    """Runs every rule of a dead letter notice."""

    rules: list[DeadLetterNoticeRule]

    def validate(self, item: DeadLetterNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_notice_validator() -> DeadLetterNoticeValidator:
    return DeadLetterNoticeValidator(
        rules=[DeadLetterNoticeRequiredUnitRule(message="dead letter notice needs a value"), DeadLetterNoticeRequiredTitleRule(message="dead letter notice needs an entry"), DeadLetterNoticeAccuracyRangeRule(min=9.1, max=3485.0), DeadLetterNoticeCodePrefixRule(prefix="Q"), DeadLetterNoticeSequenceRangeRule(min=16, max=32)],
    )


class DeadLetterNoticeStore(Protocol):
    """Keeps dead letter notices by code."""

    def find(self, code: str) -> DeadLetterNotice | None: ...

    def save(self, item: DeadLetterNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterNotice]: ...


@dataclass
class MemoryDeadLetterNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterNotice]
    order: list[str]

    def find(self, code: str) -> DeadLetterNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterNotice) -> None:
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

    def list(self) -> list[DeadLetterNotice]:
        out: list[DeadLetterNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_notice_store() -> DeadLetterNoticeStore:
    return MemoryDeadLetterNoticeStore(items={}, order=[])


@dataclass
class CachedDeadLetterNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterNoticeStore
    entries: dict[str, DeadLetterNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterNotice]:
        return self.inner.list()


def new_cached_dead_letter_notice_store(
    inner: MemoryDeadLetterNoticeStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterNoticeStore:
    return CachedDeadLetterNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterNoticeQuery:
    """Selects dead letter notices. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterNotice]) -> list[DeadLetterNotice]:
        matched: list[DeadLetterNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_notices(store: DeadLetterNoticeStore, query: DeadLetterNoticeQuery) -> list[DeadLetterNotice]:
    return query.apply(store.list())


def probe_dead_letter_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_consumer_lag_proposals_for_notice(
    items: list[RollingConsumerLagProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_dead_letter_notices_from_proposal(items: list[RollingConsumerLagProposal]) -> list[DeadLetterNotice]:
    out: list[DeadLetterNotice] = []
    for item in items:
        derived = new_dead_letter_notice(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_dead_letter_notice(item: DeadLetterNotice) -> str:
    return classify_seasonal_consumer_lag_manifest(item.net_total())
