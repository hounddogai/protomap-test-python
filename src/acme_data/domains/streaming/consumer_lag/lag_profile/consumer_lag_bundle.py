"""Consumer lag bundles: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_checkpoint.capped_consumer_lag_window import (
    CappedConsumerLagWindow,
)
from acme_data.domains.streaming.consumer_lag.lag_checkpoint.scheduled_consumer_lag_request import (
    classify_scheduled_consumer_lag_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ConsumerLagBundleStatus(StrEnum):
    """Where a consumer lag bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagBundle:
    """A consumer lag bundle as the consumer lag team keeps it."""

    code: str
    title: str
    watermark: int
    grace_days: int
    partition: str
    active: bool
    status: ConsumerLagBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagBundleStatus) -> bool:
        match self.status:
            case ConsumerLagBundleStatus.OPEN:
                match next_:
                    case ConsumerLagBundleStatus.IN_REVIEW | ConsumerLagBundleStatus.REOPENED:
                        return True
                return False
            case ConsumerLagBundleStatus.IN_REVIEW:
                return next_ == ConsumerLagBundleStatus.RESOLVED
            case ConsumerLagBundleStatus.RESOLVED:
                return next_ == ConsumerLagBundleStatus.REOPENED
            case ConsumerLagBundleStatus.REOPENED:
                match next_:
                    case ConsumerLagBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consumer lag bundle'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) - float(self.watermark), 2)

    def copy(self) -> ConsumerLagBundle:
        return ConsumerLagBundle(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            grace_days=self.grace_days,
            partition=self.partition,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_bundle(code: str, title: str) -> ConsumerLagBundle:
    """Starts a consumer lag bundle in status open."""
    return ConsumerLagBundle(
        code=code,
        title=title,
        watermark=0,
        grace_days=0,
        partition="",
        active=False,
        status=ConsumerLagBundleStatus.OPEN,
    )


class ConsumerLagBundleRule(Protocol):
    """A rule a consumer lag bundle must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagBundle) -> list[str]: ...


@dataclass
class ConsumerLagBundleAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ConsumerLagBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is above maximum"]
        return []


@dataclass
class ConsumerLagBundleTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBundleCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBundlePartitionLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBundle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBundleCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagBundleValidator:
    """Runs every rule of a consumer lag bundle."""

    rules: list[ConsumerLagBundleRule]

    def validate(self, item: ConsumerLagBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_bundle_validator() -> ConsumerLagBundleValidator:
    return ConsumerLagBundleValidator(
        rules=[ConsumerLagBundleAllowedPartitionRule(allowed=[]), ConsumerLagBundleTitleLengthRule(max_length=80), ConsumerLagBundleCodeLengthRule(max_length=86400), ConsumerLagBundlePartitionLengthRule(max_length=16), ConsumerLagBundleCodePrefixRule(prefix="REF")],
    )


class ConsumerLagBundleStore(Protocol):
    """Keeps consumer lag bundles by code."""

    def find(self, code: str) -> ConsumerLagBundle | None: ...

    def save(self, item: ConsumerLagBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagBundle]: ...


@dataclass
class MemoryConsumerLagBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagBundle]
    order: list[str]

    def find(self, code: str) -> ConsumerLagBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagBundle) -> None:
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

    def list(self) -> list[ConsumerLagBundle]:
        out: list[ConsumerLagBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_bundle_store() -> ConsumerLagBundleStore:
    return MemoryConsumerLagBundleStore(items={}, order=[])


@dataclass
class CachedConsumerLagBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagBundleStore
    entries: dict[str, ConsumerLagBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagBundle]:
        return self.inner.list()


def new_cached_consumer_lag_bundle_store(
    inner: MemoryConsumerLagBundleStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagBundleStore:
    return CachedConsumerLagBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagBundleQuery:
    """Selects consumer lag bundles. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagBundle]) -> list[ConsumerLagBundle]:
        matched: list[ConsumerLagBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_bundles(
    store: ConsumerLagBundleStore,
    query: ConsumerLagBundleQuery,
) -> list[ConsumerLagBundle]:
    return query.apply(store.list())


@dataclass
class ConsumerLagBundleCoordinator:
    """Moves consumer lag bundles through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagBundleStore
    validator: ConsumerLagBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagBundleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagBundleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_consumer_lag_bundle_coordinator(
    store: ConsumerLagBundleStore,
    clock: Clock,
) -> ConsumerLagBundleCoordinator:
    return ConsumerLagBundleCoordinator(
        store=store,
        validator=default_consumer_lag_bundle_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_consumer_lag_bundle(score: float) -> str:
    """Names the band a consumer lag bundle score falls in."""
    if score < 41.6:
        return "minimal"
    if score < 50.4:
        return "elevated"
    if score < 61.6:
        return "watch"
    return "ok"


def summarize_capped_consumer_lag_windows_for_bundle(items: list[CappedConsumerLagWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_consumer_lag_bundles_from_window(items: list[CappedConsumerLagWindow]) -> list[ConsumerLagBundle]:
    out: list[ConsumerLagBundle] = []
    for item in items:
        derived = new_consumer_lag_bundle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_consumer_lag_bundle_extra(item: ConsumerLagBundle) -> str:
    return classify_scheduled_consumer_lag_request(item.projected_volume())
