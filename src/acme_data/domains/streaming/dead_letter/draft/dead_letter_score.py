"""Dead letter scores: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_score.schema_metric import normalize_schema_metric_code
from acme_data.domains.streaming.schema.schema_score.schema_quota import SchemaQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class DeadLetterScoreStatus(StrEnum):
    """Where a dead letter score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterScore:
    """A dead letter score as the dead letter team keeps it."""

    code: str
    title: str
    sequence: int
    visible: bool
    budget: float
    status: DeadLetterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterScoreStatus) -> bool:
        match self.status:
            case DeadLetterScoreStatus.PLANNED:
                match next_:
                    case DeadLetterScoreStatus.SCHEDULED | DeadLetterScoreStatus.IN_PROGRESS:
                        return True
                return False
            case DeadLetterScoreStatus.SCHEDULED:
                return next_ == DeadLetterScoreStatus.CANCELLED
            case DeadLetterScoreStatus.IN_PROGRESS:
                return next_ == DeadLetterScoreStatus.COMPLETED
            case DeadLetterScoreStatus.COMPLETED:
                match next_:
                    case DeadLetterScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.sequence) + self.budget, 2)

    def copy(self) -> DeadLetterScore:
        return DeadLetterScore(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            visible=self.visible,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_score(code: str, title: str) -> DeadLetterScore:
    """Starts a dead letter score in status planned."""
    return DeadLetterScore(
        code=code,
        title=title,
        sequence=0,
        visible=False,
        budget=0.0,
        status=DeadLetterScoreStatus.PLANNED,
    )


class DeadLetterScoreRule(Protocol):
    """A rule a dead letter score must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterScore) -> list[str]: ...


@dataclass
class DeadLetterScoreRequiredTitleRule:
    message: str

    def check(self, item: DeadLetterScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterScoreVisibleGuardRule:
    limit: int

    def check(self, item: DeadLetterScore) -> list[str]:
        if item.visible and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while visible"]
        return []


@dataclass
class DeadLetterScoreTitleLengthRule:
    max_length: int

    def check(self, item: DeadLetterScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterScoreCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterScoreValidator:
    """Runs every rule of a dead letter score."""

    rules: list[DeadLetterScoreRule]

    def validate(self, item: DeadLetterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_score_validator() -> DeadLetterScoreValidator:
    return DeadLetterScoreValidator(
        rules=[DeadLetterScoreRequiredTitleRule(message="dead letter score needs this field"), DeadLetterScoreVisibleGuardRule(limit=120), DeadLetterScoreTitleLengthRule(max_length=86400), DeadLetterScoreCodePrefixRule(prefix="ACM")],
    )


class DeadLetterScoreStore(Protocol):
    """Keeps dead letter scores by code."""

    def find(self, code: str) -> DeadLetterScore | None: ...

    def save(self, item: DeadLetterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterScore]: ...


@dataclass
class MemoryDeadLetterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterScore]
    order: list[str]

    def find(self, code: str) -> DeadLetterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterScore) -> None:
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

    def list(self) -> list[DeadLetterScore]:
        out: list[DeadLetterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_score_store() -> DeadLetterScoreStore:
    return MemoryDeadLetterScoreStore(items={}, order=[])


@dataclass
class CachedDeadLetterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterScoreStore
    entries: dict[str, DeadLetterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterScore]:
        return self.inner.list()


def new_cached_dead_letter_score_store(
    inner: MemoryDeadLetterScoreStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterScoreStore:
    return CachedDeadLetterScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterScoreQuery:
    """Selects dead letter scores. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterScore]) -> list[DeadLetterScore]:
        matched: list[DeadLetterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_scores(store: DeadLetterScoreStore, query: DeadLetterScoreQuery) -> list[DeadLetterScore]:
    return query.apply(store.list())


def dead_letter_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_dead_letter_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_schema_quotas_for_score(items: list[SchemaQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_dead_letter_scores_from_quota(items: list[SchemaQuota]) -> list[DeadLetterScore]:
    out: list[DeadLetterScore] = []
    for item in items:
        derived = new_dead_letter_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_dead_letter_score(item: DeadLetterScore) -> str:
    return normalize_schema_metric_code(item.code)
