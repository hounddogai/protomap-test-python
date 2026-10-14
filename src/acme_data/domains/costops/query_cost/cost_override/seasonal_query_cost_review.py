"""Seasonal query cost reviews: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalQueryCostReviewStatus(StrEnum):
    """Where a seasonal query cost review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalQueryCostReview:
    """A seasonal query cost review as the query cost team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    notes: str
    visible: bool
    starts_at: int
    status: SeasonalQueryCostReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostReviewStatus) -> bool:
        match self.status:
            case SeasonalQueryCostReviewStatus.REQUESTED:
                return next_ == SeasonalQueryCostReviewStatus.GRANTED or next_ == SeasonalQueryCostReviewStatus.EXPIRED
            case SeasonalQueryCostReviewStatus.GRANTED:
                match next_:
                    case SeasonalQueryCostReviewStatus.EXPIRED:
                        return True
                return False
            case SeasonalQueryCostReviewStatus.REVOKED:
                match next_:
                    case SeasonalQueryCostReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryCostReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> SeasonalQueryCostReview:
        return SeasonalQueryCostReview(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            notes=self.notes,
            visible=self.visible,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_query_cost_review(code: str, label: str) -> SeasonalQueryCostReview:
    """Starts a seasonal query cost review in status requested."""
    return SeasonalQueryCostReview(
        code=code,
        label=label,
        attributes={},
        notes="",
        visible=False,
        starts_at=0,
        status=SeasonalQueryCostReviewStatus.REQUESTED,
    )


class SeasonalQueryCostReviewRule(Protocol):
    """A rule a seasonal query cost review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryCostReview) -> list[str]: ...


@dataclass
class SeasonalQueryCostReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class SeasonalQueryCostReviewCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostReviewNotesLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryCostReviewCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalQueryCostReviewRequiredLabelRule:
    message: str

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryCostReviewStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryCostReview) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryCostReviewValidator:
    """Runs every rule of a seasonal query cost review."""

    rules: list[SeasonalQueryCostReviewRule]

    def validate(self, item: SeasonalQueryCostReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalQueryCostReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryCostReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_cost_review_validator() -> SeasonalQueryCostReviewValidator:
    return SeasonalQueryCostReviewValidator(
        rules=[SeasonalQueryCostReviewAllowedLabelRule(allowed=["capped", "rolling"]), SeasonalQueryCostReviewCodeLengthRule(max_length=16), SeasonalQueryCostReviewNotesLengthRule(max_length=64), SeasonalQueryCostReviewCodePrefixRule(prefix="OPS"), SeasonalQueryCostReviewRequiredLabelRule(message="seasonal query cost review needs an entry"), SeasonalQueryCostReviewStartsAtRangeRule(min=255, max=255)],
    )


class SeasonalQueryCostReviewStore(Protocol):
    """Keeps seasonal query cost reviews by code."""

    def find(self, code: str) -> SeasonalQueryCostReview | None: ...

    def save(self, item: SeasonalQueryCostReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryCostReview]: ...


@dataclass
class MemorySeasonalQueryCostReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryCostReview]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryCostReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryCostReview) -> None:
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

    def list(self) -> list[SeasonalQueryCostReview]:
        out: list[SeasonalQueryCostReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_cost_review_store() -> SeasonalQueryCostReviewStore:
    return MemorySeasonalQueryCostReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryCostReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryCostReviewStore
    entries: dict[str, SeasonalQueryCostReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryCostReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryCostReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryCostReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryCostReview]:
        return self.inner.list()


def new_cached_seasonal_query_cost_review_store(
    inner: MemorySeasonalQueryCostReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryCostReviewStore:
    return CachedSeasonalQueryCostReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryCostReviewQuery:
    """Selects seasonal query cost reviews. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryCostReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryCostReview]) -> list[SeasonalQueryCostReview]:
        matched: list[SeasonalQueryCostReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_cost_reviews(
    store: SeasonalQueryCostReviewStore,
    query: SeasonalQueryCostReviewQuery,
) -> list[SeasonalQueryCostReview]:
    return query.apply(store.list())


@dataclass
class SeasonalQueryCostReviewManager:
    """Moves seasonal query cost reviews through their life cycle and keeps a journal of what it did."""

    store: SeasonalQueryCostReviewStore
    validator: SeasonalQueryCostReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query cost review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQueryCostReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query cost review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQueryCostReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_query_cost_review_manager(
    store: SeasonalQueryCostReviewStore,
    clock: Clock,
) -> SeasonalQueryCostReviewManager:
    return SeasonalQueryCostReviewManager(
        store=store,
        validator=default_seasonal_query_cost_review_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_query_cost_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35546.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35546.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_query_cost_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-query-cost-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
