"""Tiered rollback scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class TieredRollbackScoreStatus(StrEnum):
    """Where a tiered rollback score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredRollbackScore:
    """A tiered rollback score as the rollback team keeps it."""

    code: str
    label: str
    quantity: int
    ratio: float
    source: str
    active: bool
    watermark: int
    duration_minutes: int
    updated_at: int
    reviewer: str
    status: TieredRollbackScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRollbackScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredRollbackScoreStatus) -> bool:
        match self.status:
            case TieredRollbackScoreStatus.PLANNED:
                match next_:
                    case TieredRollbackScoreStatus.SCHEDULED | TieredRollbackScoreStatus.COMPLETED:
                        return True
                return False
            case TieredRollbackScoreStatus.SCHEDULED:
                return next_ == TieredRollbackScoreStatus.COMPLETED
            case TieredRollbackScoreStatus.IN_PROGRESS:
                return next_ == TieredRollbackScoreStatus.CANCELLED
            case TieredRollbackScoreStatus.COMPLETED:
                match next_:
                    case TieredRollbackScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRollbackScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rollback score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) * self.ratio, 2)

    def copy(self) -> TieredRollbackScore:
        return TieredRollbackScore(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            ratio=self.ratio,
            source=self.source,
            active=self.active,
            watermark=self.watermark,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_rollback_score(code: str, label: str) -> TieredRollbackScore:
    """Starts a tiered rollback score in status planned."""
    return TieredRollbackScore(
        code=code,
        label=label,
        quantity=0,
        ratio=0.0,
        source="",
        active=False,
        watermark=0,
        duration_minutes=0,
        updated_at=0,
        reviewer="",
        status=TieredRollbackScoreStatus.PLANNED,
    )


class TieredRollbackScoreRule(Protocol):
    """A rule a tiered rollback score must pass. Check returns its problems, or none."""

    def check(self, item: TieredRollbackScore) -> list[str]: ...


@dataclass
class TieredRollbackScoreRequiredSourceRule:
    message: str

    def check(self, item: TieredRollbackScore) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackScoreRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredRollbackScore) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredRollbackScoreReviewerLengthRule:
    max_length: int

    def check(self, item: TieredRollbackScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRollbackScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredRollbackScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class TieredRollbackScoreRequiredReviewerRule:
    message: str

    def check(self, item: TieredRollbackScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackScoreValidator:
    """Runs every rule of a tiered rollback score."""

    rules: list[TieredRollbackScoreRule]

    def validate(self, item: TieredRollbackScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRollbackScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRollbackScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rollback_score_validator() -> TieredRollbackScoreValidator:
    return TieredRollbackScoreValidator(
        rules=[TieredRollbackScoreRequiredSourceRule(message="tiered rollback score needs a value"), TieredRollbackScoreRatioRangeRule(min=6.6, max=1865.7), TieredRollbackScoreReviewerLengthRule(max_length=80), TieredRollbackScoreAllowedCodeRule(allowed=["weighted", "rolling"]), TieredRollbackScoreRequiredReviewerRule(message="tiered rollback score needs a value")],
    )


class TieredRollbackScoreStore(Protocol):
    """Keeps tiered rollback scores by code."""

    def find(self, code: str) -> TieredRollbackScore | None: ...

    def save(self, item: TieredRollbackScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRollbackScore]: ...


@dataclass
class MemoryTieredRollbackScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRollbackScore]
    order: list[str]

    def find(self, code: str) -> TieredRollbackScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRollbackScore) -> None:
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

    def list(self) -> list[TieredRollbackScore]:
        out: list[TieredRollbackScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rollback_score_store() -> TieredRollbackScoreStore:
    return MemoryTieredRollbackScoreStore(items={}, order=[])


@dataclass
class CachedTieredRollbackScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRollbackScoreStore
    entries: dict[str, TieredRollbackScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRollbackScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRollbackScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRollbackScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRollbackScore]:
        return self.inner.list()


def new_cached_tiered_rollback_score_store(
    inner: MemoryTieredRollbackScoreStore,
    ttl: int,
    clock: Clock,
) -> TieredRollbackScoreStore:
    return CachedTieredRollbackScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRollbackScoreQuery:
    """Selects tiered rollback scores. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRollbackScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRollbackScore]) -> list[TieredRollbackScore]:
        matched: list[TieredRollbackScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rollback_scores(
    store: TieredRollbackScoreStore,
    query: TieredRollbackScoreQuery,
) -> list[TieredRollbackScore]:
    return query.apply(store.list())


@dataclass
class TieredRollbackScoreView:
    """How screens and exports show a tiered rollback score."""

    code: str
    label: str
    quantity: str
    ratio: str
    source_text: str
    active_text: str
    watermark: str
    duration_minutes: str
    updated_at_text: str
    reviewer: str
    status_label: str


def to_tiered_rollback_score_view(item: TieredRollbackScore) -> TieredRollbackScoreView:
    return TieredRollbackScoreView(
        code=item.code,
        label=item.label,
        quantity=str(item.quantity),
        ratio=format(item.ratio, ".2f"),
        source_text=item.source,
        active_text=f"{item.active}",
        watermark=str(item.watermark),
        duration_minutes=str(item.duration_minutes),
        updated_at_text=str(item.updated_at),
        reviewer=truncate(item.reviewer, 64),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rollback_score_views(items: list[TieredRollbackScore]) -> list[TieredRollbackScoreView]:
    views: list[TieredRollbackScoreView] = []
    for item in items:
        views.append(to_tiered_rollback_score_view(item))
    return views


def sum_tiered_rollback_score_view(view: TieredRollbackScoreView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ratio = float(view.ratio)
    parsed_watermark = int(view.watermark)
    return float(parsed_quantity) + parsed_ratio + float(parsed_watermark)


@dataclass
class TieredRollbackScoreManager:
    """Moves tiered rollback scores through their life cycle and keeps a journal of what it did."""

    store: TieredRollbackScoreStore
    validator: TieredRollbackScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback score {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRollbackScoreStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRollbackScoreStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_tiered_rollback_score_manager(store: TieredRollbackScoreStore, clock: Clock) -> TieredRollbackScoreManager:
    return TieredRollbackScoreManager(
        store=store,
        validator=default_tiered_rollback_score_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_rollback_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_tiered_rollback_score(score: float) -> str:
    """Names the band a tiered rollback score score falls in."""
    if score < 5.2:
        return "watch"
    if score < 70.0:
        return "critical"
    if score < 79.9:
        return "medium"
    return "ok"
