"""Partition plan scores: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.bundle.topic_bundle import TopicBundle, classify_topic_bundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PartitionPlanScoreStatus(StrEnum):
    """Where a partition plan score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanScore:
    """A partition plan score. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    column: str
    partition: str
    updated_at: int
    score: float
    tags: list[str]
    duration_minutes: int
    status: PartitionPlanScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanScoreStatus) -> bool:
        match self.status:
            case PartitionPlanScoreStatus.NEW:
                return next_ == PartitionPlanScoreStatus.DONE
            case PartitionPlanScoreStatus.QUEUED:
                return next_ == PartitionPlanScoreStatus.RUNNING
            case PartitionPlanScoreStatus.RUNNING:
                match next_:
                    case PartitionPlanScoreStatus.DONE | PartitionPlanScoreStatus.FAILED:
                        return True
                return False
            case PartitionPlanScoreStatus.DONE:
                match next_:
                    case PartitionPlanScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) - self.ceiling, 2)

    def copy(self) -> PartitionPlanScore:
        return PartitionPlanScore(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            column=self.column,
            partition=self.partition,
            updated_at=self.updated_at,
            score=self.score,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_partition_plan_score(code: str, name: str) -> PartitionPlanScore:
    """Starts a partition plan score in status new."""
    return PartitionPlanScore(
        code=code,
        name=name,
        ceiling=0.0,
        column="",
        partition="",
        updated_at=0,
        score=0.0,
        tags=[],
        duration_minutes=0,
        status=PartitionPlanScoreStatus.NEW,
    )


class PartitionPlanScoreRule(Protocol):
    """A rule a partition plan score must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanScore) -> list[str]: ...


@dataclass
class PartitionPlanScoreRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanScoreUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanScore) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanScoreScoreRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanScore) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanScoreColumnLengthRule:
    max_length: int

    def check(self, item: PartitionPlanScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanScoreValidator:
    """Runs every rule of a partition plan score."""

    rules: list[PartitionPlanScoreRule]

    def validate(self, item: PartitionPlanScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_score_validator() -> PartitionPlanScoreValidator:
    return PartitionPlanScoreValidator(
        rules=[PartitionPlanScoreRequiredNameRule(message="partition plan score needs a value"), PartitionPlanScoreUpdatedAtRangeRule(min=64, max=80), PartitionPlanScoreScoreRangeRule(min=4.9, max=3579.3), PartitionPlanScoreColumnLengthRule(max_length=255)],
    )


class PartitionPlanScoreStore(Protocol):
    """Keeps partition plan scores by code."""

    def find(self, code: str) -> PartitionPlanScore | None: ...

    def save(self, item: PartitionPlanScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanScore]: ...


@dataclass
class MemoryPartitionPlanScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanScore]
    order: list[str]

    def find(self, code: str) -> PartitionPlanScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanScore) -> None:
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

    def list(self) -> list[PartitionPlanScore]:
        out: list[PartitionPlanScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_score_store() -> PartitionPlanScoreStore:
    return MemoryPartitionPlanScoreStore(items={}, order=[])


@dataclass
class CachedPartitionPlanScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanScoreStore
    entries: dict[str, PartitionPlanScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanScore]:
        return self.inner.list()


def new_cached_partition_plan_score_store(
    inner: MemoryPartitionPlanScoreStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanScoreStore:
    return CachedPartitionPlanScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanScoreQuery:
    """Selects partition plan scores. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanScore]) -> list[PartitionPlanScore]:
        matched: list[PartitionPlanScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_scores(
    store: PartitionPlanScoreStore,
    query: PartitionPlanScoreQuery,
) -> list[PartitionPlanScore]:
    return query.apply(store.list())


@dataclass
class PartitionPlanScoreView:
    """How screens and exports show a partition plan score."""

    code_text: str
    name: str
    ceiling: str
    column: str
    partition: str
    updated_at_text: str
    score: str
    duration_minutes: str
    status_label: str


def to_partition_plan_score_view(item: PartitionPlanScore) -> PartitionPlanScoreView:
    return PartitionPlanScoreView(
        code_text=item.code,
        name=truncate(item.name, 80),
        ceiling=format(item.ceiling, ".2f"),
        column=item.column,
        partition=item.partition,
        updated_at_text=str(item.updated_at),
        score=format(item.score, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_score_views(items: list[PartitionPlanScore]) -> list[PartitionPlanScoreView]:
    views: list[PartitionPlanScoreView] = []
    for item in items:
        views.append(to_partition_plan_score_view(item))
    return views


def sum_partition_plan_score_view(view: PartitionPlanScoreView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_updated_at = int(view.updated_at_text)
    parsed_score = float(view.score)
    return parsed_ceiling + float(parsed_updated_at) + parsed_score


@dataclass
class PartitionPlanScoreDesk:
    """Moves partition plan scores through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanScoreStore
    validator: PartitionPlanScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_partition_plan_score_desk(store: PartitionPlanScoreStore, clock: Clock) -> PartitionPlanScoreDesk:
    return PartitionPlanScoreDesk(
        store=store,
        validator=default_partition_plan_score_validator(),
        clock=clock,
        journal=[],
    )


def partition_plan_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_partition_plan_score_code(code: str) -> str:
    """Puts a partition plan score code in its canonical PPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPS-"):
        return clean
    return f"PPS-{clean.replace(' ', '-')}"


def partition_plan_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_partition_plan_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_topic_bundles_for_score(items: list[TopicBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_partition_plan_scores_from_bundle(items: list[TopicBundle]) -> list[PartitionPlanScore]:
    out: list[PartitionPlanScore] = []
    for item in items:
        derived = new_partition_plan_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_partition_plan_score(item: PartitionPlanScore) -> str:
    return classify_topic_bundle(item.net_volume())
