"""Regional consumer lag reviews: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.profile.replay_profile import ReplayProfile
from acme_data.domains.streaming.replay.profile.seasonal_replay_slot import classify_seasonal_replay_slot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalConsumerLagReviewStatus(StrEnum):
    """Where a regional consumer lag review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalConsumerLagReview:
    """A regional consumer lag review. Its code is unique within a tenant."""

    code: str
    name: str
    drift: float
    unit: str
    archived: bool
    category: str
    amount: float
    floor_value: float
    pinned: bool
    status: RegionalConsumerLagReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsumerLagReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsumerLagReviewStatus) -> bool:
        match self.status:
            case RegionalConsumerLagReviewStatus.IDLE:
                return next_ == RegionalConsumerLagReviewStatus.READY or next_ == RegionalConsumerLagReviewStatus.DRAINING
            case RegionalConsumerLagReviewStatus.WARMING:
                match next_:
                    case RegionalConsumerLagReviewStatus.STOPPED:
                        return True
                return False
            case RegionalConsumerLagReviewStatus.READY:
                match next_:
                    case RegionalConsumerLagReviewStatus.DRAINING | RegionalConsumerLagReviewStatus.STOPPED:
                        return True
                return False
            case RegionalConsumerLagReviewStatus.DRAINING:
                return next_ == RegionalConsumerLagReviewStatus.STOPPED
        return False

    def move_to(self, next_: RegionalConsumerLagReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consumer lag review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_load(self) -> float:
        return round(self.amount - self.drift, 2)

    def copy(self) -> RegionalConsumerLagReview:
        return RegionalConsumerLagReview(
            code=self.code,
            name=self.name,
            drift=self.drift,
            unit=self.unit,
            archived=self.archived,
            category=self.category,
            amount=self.amount,
            floor_value=self.floor_value,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_consumer_lag_review(code: str, name: str) -> RegionalConsumerLagReview:
    """Starts a regional consumer lag review in status idle."""
    return RegionalConsumerLagReview(
        code=code,
        name=name,
        drift=0.0,
        unit="",
        archived=False,
        category="",
        amount=0.0,
        floor_value=0.0,
        pinned=False,
        status=RegionalConsumerLagReviewStatus.IDLE,
    )


class RegionalConsumerLagReviewRule(Protocol):
    """A rule a regional consumer lag review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsumerLagReview) -> list[str]: ...


@dataclass
class RegionalConsumerLagReviewRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsumerLagReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsumerLagReviewRequiredUnitRule:
    message: str

    def check(self, item: RegionalConsumerLagReview) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsumerLagReviewArchivedGuardRule:
    limit: float

    def check(self, item: RegionalConsumerLagReview) -> list[str]:
        if item.archived and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalConsumerLagReviewValidator:
    """Runs every rule of a regional consumer lag review."""

    rules: list[RegionalConsumerLagReviewRule]

    def validate(self, item: RegionalConsumerLagReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsumerLagReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsumerLagReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consumer_lag_review_validator() -> RegionalConsumerLagReviewValidator:
    return RegionalConsumerLagReviewValidator(
        rules=[RegionalConsumerLagReviewRequiredCodeRule(message="regional consumer lag review needs an entry"), RegionalConsumerLagReviewRequiredUnitRule(message="regional consumer lag review needs this field"), RegionalConsumerLagReviewArchivedGuardRule(limit=3.4)],
    )


class RegionalConsumerLagReviewStore(Protocol):
    """Keeps regional consumer lag reviews by code."""

    def find(self, code: str) -> RegionalConsumerLagReview | None: ...

    def save(self, item: RegionalConsumerLagReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsumerLagReview]: ...


@dataclass
class MemoryRegionalConsumerLagReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsumerLagReview]
    order: list[str]

    def find(self, code: str) -> RegionalConsumerLagReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsumerLagReview) -> None:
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

    def list(self) -> list[RegionalConsumerLagReview]:
        out: list[RegionalConsumerLagReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consumer_lag_review_store() -> RegionalConsumerLagReviewStore:
    return MemoryRegionalConsumerLagReviewStore(items={}, order=[])


@dataclass
class CachedRegionalConsumerLagReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsumerLagReviewStore
    entries: dict[str, RegionalConsumerLagReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsumerLagReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsumerLagReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsumerLagReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsumerLagReview]:
        return self.inner.list()


def new_cached_regional_consumer_lag_review_store(
    inner: MemoryRegionalConsumerLagReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsumerLagReviewStore:
    return CachedRegionalConsumerLagReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsumerLagReviewQuery:
    """Selects regional consumer lag reviews. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsumerLagReview) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsumerLagReview]) -> list[RegionalConsumerLagReview]:
        matched: list[RegionalConsumerLagReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consumer_lag_reviews(
    store: RegionalConsumerLagReviewStore,
    query: RegionalConsumerLagReviewQuery,
) -> list[RegionalConsumerLagReview]:
    return query.apply(store.list())


@dataclass
class RegionalConsumerLagReviewManager:
    """Moves regional consumer lag reviews through their life cycle and keeps a journal of what it did."""

    store: RegionalConsumerLagReviewStore
    validator: RegionalConsumerLagReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consumer lag review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsumerLagReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consumer lag review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsumerLagReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_regional_consumer_lag_review_manager(
    store: RegionalConsumerLagReviewStore,
    clock: Clock,
) -> RegionalConsumerLagReviewManager:
    return RegionalConsumerLagReviewManager(
        store=store,
        validator=default_regional_consumer_lag_review_validator(),
        clock=clock,
        journal=[],
    )


def merge_regional_consumer_lag_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_consumer_lag_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_consumer_lag_review(score: float) -> str:
    """Names the band a regional consumer lag review score falls in."""
    if score < 53.3:
        return "watch"
    if score < 60.1:
        return "medium"
    return "minimal"


def summarize_replay_profiles_for_review(items: list[ReplayProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_consumer_lag_reviews_from_profile(
    items: list[ReplayProfile],
) -> list[RegionalConsumerLagReview]:
    out: list[RegionalConsumerLagReview] = []
    for item in items:
        derived = new_regional_consumer_lag_review(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_regional_consumer_lag_review(item: RegionalConsumerLagReview) -> str:
    return classify_seasonal_replay_slot(item.adjusted_load())
